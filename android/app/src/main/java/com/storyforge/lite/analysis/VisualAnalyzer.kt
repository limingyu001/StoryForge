package com.storyforge.lite.analysis

import android.graphics.Bitmap
import android.graphics.BitmapFactory
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.doubleOrNull
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.put
import java.io.ByteArrayOutputStream
import java.io.File
import java.text.Normalizer
import java.util.Collections
import java.util.Locale
import java.util.concurrent.Callable
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import kotlin.math.max
import kotlin.math.min

class VisualAnalyzer(
    private val cloud: CloudModelClient,
    private val runDir: File,
) {
    data class VideoVisualOutput(val visual: VisualResult, val warnings: List<WarningInfo>)

    fun analyzeVideo(
        sampler: VideoSampler,
        segments: List<SegmentSpan>,
        signals: List<ChangeSignalRecord>,
        onSegmentDone: (Int, Int) -> Unit = { _, _ -> },
    ): VideoVisualOutput {
        val warnings = Collections.synchronizedList(ArrayList<WarningInfo>())
        val results = arrayOfNulls<VisualSegmentResult>(segments.size)
        val workers = min(2, max(1, segments.size))
        val pool = Executors.newFixedThreadPool(workers)
        try {
            val futures = segments.mapIndexed { index, segment ->
                val segmentSignals = signals.filter { it.segmentId == segment.segmentId }
                pool.submit(Callable {
                    val frames = sampler.sampleFrames(segment, segmentSignals, runDir)
                    val result = if (frames.isEmpty()) {
                        VisualSegmentResult(
                            segmentId = segment.segmentId,
                            span = segment.span,
                            frames = emptyList(),
                            summary = "该时段无可用画面（黑屏/纯色/失焦/冻结）。",
                            changes = emptyList(),
                            status = "no_usable_frames",
                            changeSignals = segmentSignals,
                        )
                    } else {
                        val described = describeFrames(frames)
                        val summaryResult = summarizeSegment(segment, described)
                        if (summaryResult.fallback) {
                            warnings.add(WarningInfo("visual_summary_fallback", "镜头摘要模型返回无法解析，已使用帧描述兜底", "visual", 1))
                        }
                        VisualSegmentResult(
                            segmentId = segment.segmentId,
                            span = segment.span,
                            frames = described,
                            summary = summaryResult.summary,
                            changes = summaryResult.changes,
                            status = "ok",
                            changeSignals = segmentSignals,
                        )
                    }
                    results[index] = result
                    onSegmentDone(index, segments.size)
                    result
                })
            }
            for (future in futures) {
                try {
                    future.get()
                } catch (error: java.util.concurrent.ExecutionException) {
                    throw error.cause ?: error
                }
            }
        } finally {
            pool.shutdown()
            runCatching { pool.awaitTermination(2, TimeUnit.SECONDS) }
        }

        val ordered = results.filterNotNull()
        val selected = HashMap<String, MutableList<String>>()
        for (segment in ordered) {
            for (frame in segment.frames) {
                val signalId = frame.changeSignalId ?: continue
                selected.getOrPut(signalId) { ArrayList() }.add(frame.frameId)
            }
        }
        val updatedSignals = signals.map { signal ->
            val ids = selected[signal.signalId] ?: emptyList()
            signal.copy(selectedFrameIds = ids, pairComplete = ids.size >= 2)
        }
        val byId = updatedSignals.associateBy { it.signalId }
        val updatedSegments = ordered.map { segment ->
            segment.copy(changeSignals = segment.changeSignals.mapNotNull { byId[it.signalId] })
        }
        return VideoVisualOutput(VisualResult(updatedSegments, emptyList(), updatedSignals, "ok"), warnings.toList())
    }

    /** Describe frames in batches of 4 with the same prompt/JSON contract as the PC engine. */
    fun describeFrames(frames: List<FrameRecord>): List<FrameRecord> {
        val descriptions = HashMap<String, String>()
        for (batch in frames.chunked(AnalysisConfig.DESCRIBE_BATCH_SIZE)) {
            val parts = ArrayList<ContentPart>()
            for (frame in batch) {
                parts.add(ContentPart.Text("帧 " + frame.frameId + "（" + frame.timestampMs + " ms）："))
                parts.add(ContentPart.Image(modelFrameBytes(frame)))
            }
            val ids = batch.joinToString(", ") { it.frameId }
            parts.add(
                ContentPart.Text(
                    "请按顺序客观描述以上 " + batch.size + " 张视频帧，每张一到两句话，" +
                        "描述场景、人物、动作、物体和文字，不要推测剧情。\n" +
                        "必须恰好覆盖这些 frame_id：" + ids + "。\n" +
                        "只输出 JSON 数组，不要 Markdown，不要解释，格式：\n" +
                        "[{\"frame_id\":\"f00000000\",\"description\":\"…\"}]",
                ),
            )
            val payload: JsonArray? = try {
                val text = cloud.visionChat(
                    purpose = "vision",
                    parts = parts,
                    temperature = 0.0,
                    maxTokens = min(2048, max(512, 160 * batch.size)),
                )
                AnalysisJson.parseLooseArray(text)
            } catch (error: ModelNotConfiguredException) {
                throw error
            } catch (error: ModelCallException) {
                null
            }
            if (payload != null) {
                val required = batch.map { it.frameId }.toSet()
                for (element in payload) {
                    val item = element as? JsonObject ?: continue
                    val frameId = (item["frame_id"] as? JsonPrimitive)?.contentOrNullString() ?: continue
                    val description = (item["description"] as? JsonPrimitive)?.contentOrNullString()?.trim() ?: continue
                    if (frameId in required && frameId !in descriptions && description.isNotEmpty()) {
                        descriptions[frameId] = description
                    }
                }
            }
            for (frame in batch) {
                if (frame.frameId !in descriptions) {
                    descriptions[frame.frameId] = describeSingleFrame(frame)
                }
            }
        }
        return frames.map { frame ->
            val description = descriptions[frame.frameId]?.trim().orEmpty()
            if (description.isEmpty()) throw ModelCallException("Empty model frame description: " + frame.frameId)
            frame.copy(description = description)
        }
    }

    private fun describeSingleFrame(frame: FrameRecord): String {
        val source = File(runDir, frame.file ?: throw ModelCallException("帧文件缺失：" + frame.frameId))
        val modelFile = FrameImages.modelFrame(source, runDir)
        val seconds = String.format(Locale.US, "%.2f", frame.timestampMs / 1000.0)
        val prompt = "这是视频第 " + seconds + " 秒的画面。请客观描述看到的场景、人物、动作、物体和文字，不要推测剧情，用一到两句话回答。"
        val partsFor: (File) -> List<ContentPart> = { file ->
            listOf(ContentPart.Text(prompt), ContentPart.Image(file.readBytes()))
        }
        try {
            return cloud.visionChat("vision", partsFor(modelFile), temperature = 0.0, maxTokens = 512).trim()
        } catch (error: ModelNotConfiguredException) {
            throw error
        } catch (error: ModelCallException) {
            if (modelFile != source) {
                return cloud.visionChat("vision", partsFor(source), temperature = 0.0, maxTokens = 512).trim()
            }
            throw error
        }
    }

    private fun modelFrameBytes(frame: FrameRecord): ByteArray {
        val source = File(runDir, frame.file ?: throw ModelCallException("帧文件缺失：" + frame.frameId))
        return FrameImages.modelFrame(source, runDir).readBytes()
    }

    data class SegmentSummaryResult(val summary: String, val changes: List<VisualChange>, val fallback: Boolean)

    /** Calls the model with the PC segment-summary prompt and validates changes conservatively. */
    fun summarizeSegment(segment: SegmentSpan, frames: List<FrameRecord>): SegmentSummaryResult {
        val lines = frames.joinToString("\n") { frame ->
            val signal = if (frame.changeSignalId != null) " signal=" + frame.changeSignalId else ""
            val duplicate = if (frame.nearDuplicateOf != null) " near_duplicate_of=" + frame.nearDuplicateOf else ""
            "[" + frame.frameId + " " + frame.timestampMs + " ms reason=" + frame.reason + signal + duplicate + "] " + (frame.description ?: "（无描述）")
        }
        val prompt = "以下是一个视频镜头内按时间排序的帧描述，镜头区间为 " +
            segment.span.startMs + "–" + segment.span.endMs + " ms。\n" +
            "请完成两件事：\n" +
            "1. 用一到三句话概括这个镜头的内容，不超过 80 字；\n" +
            "2. 找出画面发生明显变化的时间段，给出区间、变化描述和支撑这次变化的帧。\n" +
            "判断标准：主体、动作、场景、构图或画面内容发生可见变化；同一主体的轻微位移、镜头抖动、光照差异或压缩噪点不算变化。\n" +
            "标记为 reason=change 的帧是系统按帧差选出的变化点；同一 signal= 的前后帧应优先作为一次变化的证据。\n" +
            "变化必须由至少两帧共同体现（前后对比），frame_ids 只能引用给出的帧 id；没有明显变化就让 changes 为空数组。\n" +
            "只输出 JSON，不要 Markdown 代码块，格式为：\n" +
            "{\"summary\": \"…\", \"changes\": [{\"start_ms\": 0, \"end_ms\": 2000, \"frame_ids\": [\"f00000000\", \"f00002000\"], \"description\": \"…\", \"confidence\": 0.9}]}\n" +
            "confidence 为 0 到 1 的自评支持度，不是准确率；证据弱时不要输出变化。" +
            "必须明确引用变化前后的已知帧，不要为无证据的变化补帧。" +
            "引用帧的首尾时间至少相隔 " + AnalysisConfig.CHANGE_MIN_SPAN_MS + " ms，" +
            "相邻证据帧间隔不超过 " + AnalysisConfig.CHANGE_MAX_FRAME_GAP_MS + " ms。\n" +
            "要求：每条变化描述不超过 40 字；时间单位为毫秒，" +
            "changes 按时间排序、互不重叠且 start_ms < end_ms，" +
            "全部落在 " + segment.span.startMs + "–" + segment.span.endMs + " 之间；" +
            "只依据帧描述作答，不要编造。\n\n各帧描述：\n" + lines

        var text = try {
            cloud.chatText("vision", prompt, temperature = 0.0, maxTokens = 4096)
        } catch (error: ModelNotConfiguredException) {
            throw error
        } catch (error: ModelCallException) {
            return fallbackSummary(frames)
        }
        var payload = AnalysisJson.parseLooseObject(text)
        if (payload == null) {
            val repair = "上一次输出不是合法 JSON。请只输出合法 JSON，不要 Markdown，不要解释。\n原任务：\n" + prompt
            text = try {
                cloud.chatText("vision", repair, temperature = 0.0, maxTokens = 4096)
            } catch (error: ModelCallException) {
                return fallbackSummary(frames)
            }
            payload = AnalysisJson.parseLooseObject(text)
        }
        if (payload == null) return fallbackSummary(frames)
        return try {
            val (summary, changes) = parseSummary(payload, segment, frames)
            SegmentSummaryResult(summary, changes, false)
        } catch (_: RuntimeException) {
            fallbackSummary(frames)
        }
    }

    private fun fallbackSummary(frames: List<FrameRecord>): SegmentSummaryResult {
        val text = frames.mapNotNull { it.description?.trim()?.takeIf(String::isNotEmpty) }.joinToString("；")
        val summary = text.take(80).ifBlank { "未生成场景摘要。" }
        return SegmentSummaryResult(summary, emptyList(), true)
    }

    /** Port of storyforge/visual_changes.py parse_summary (conservative validation, no invented frames). */
    private fun parseSummary(payload: JsonObject, segment: SegmentSpan, frames: List<FrameRecord>): Pair<String, List<VisualChange>> {
        val summary = (payload["summary"] as? JsonPrimitive)?.contentOrNullString()?.trim()
            ?: throw RuntimeException("Visual summary must contain nonempty summary text")
        if (summary.isEmpty()) throw RuntimeException("Visual summary must contain nonempty summary text")
        val changeItems = payload["changes"] as? JsonArray ?: throw RuntimeException("Visual summary changes must be an array")
        val known = LinkedHashMap<String, FrameRecord>()
        for (frame in frames) known[frame.frameId] = frame
        if (known.size != frames.size || frames.any { it.frameId.isEmpty() || it.timestampMs < segment.span.startMs || it.timestampMs >= segment.span.endMs }) {
            throw RuntimeException("Visual evidence frames have duplicate IDs or invalid timestamps")
        }
        data class Candidate(val change: VisualChange, val confidence: Double)
        val candidates = ArrayList<Candidate>()
        for (element in changeItems) {
            val item = element as? JsonObject ?: continue
            val confidence = strictDouble(item["confidence"]) ?: continue
            if (confidence < 0.0 || confidence > 1.0 || confidence < AnalysisConfig.CHANGE_MIN_CONFIDENCE) continue
            val start = strictInt(item["start_ms"]) ?: continue
            val end = strictInt(item["end_ms"]) ?: continue
            if (start < segment.span.startMs || end > segment.span.endMs || start >= end) continue
            val description = (item["description"] as? JsonPrimitive)?.contentOrNullString()?.trim() ?: continue
            if (description.isEmpty()) continue
            val refsArray = item["frame_ids"] as? JsonArray ?: continue
            val refs = ArrayList<String>()
            var invalid = false
            for (refElement in refsArray) {
                val ref = (refElement as? JsonPrimitive)?.contentOrNullString() ?: run { invalid = true; "" }
                if (ref.isEmpty() || ref !in known) invalid = true
                if (!invalid && ref !in refs) refs.add(ref)
            }
            if (invalid || refs.isEmpty()) continue
            refs.sortWith(compareBy({ known[it]!!.timestampMs }, { it }))
            val times = refs.map { known[it]!!.timestampMs }.distinct().sorted()
            if (times.size < 2) continue
            if (times.first() < start || times.last() > end) continue
            if (times.last() - times.first() < AnalysisConfig.CHANGE_MIN_SPAN_MS) continue
            var gapTooLarge = false
            for (index in 0 until times.size - 1) {
                if (times[index + 1] - times[index] > AnalysisConfig.CHANGE_MAX_FRAME_GAP_MS) gapTooLarge = true
            }
            if (gapTooLarge) continue
            val descriptions = refs.map { known[it]!!.description?.trim().orEmpty() }
            if (descriptions.any { it.isEmpty() }) continue
            if (descriptions.map { normalizeText(it) }.distinct().size < 2) continue
            candidates.add(Candidate(VisualChange(TimeSpan(times.first(), times.last()), description, refs, confidence), confidence))
        }
        val selected = ArrayList<VisualChange>()
        val ordered = candidates.sortedWith(
            compareByDescending<Candidate> { it.confidence }
                .thenBy { it.change.span.endMs - it.change.span.startMs }
                .thenBy { it.change.span.startMs }
                .thenBy { it.change.span.endMs }
                .thenBy { it.change.description }
                .thenBy { it.change.frameIds.joinToString(",") },
        )
        for (candidate in ordered) {
            val change = candidate.change
            if (selected.any { change.span.startMs < it.span.endMs && it.span.startMs < change.span.endMs }) continue
            selected.add(change)
        }
        selected.sortWith(compareBy({ it.span.startMs }, { it.span.endMs }, { it.description }))
        return summary to selected
    }

    private fun normalizeText(text: String): String =
        Normalizer.normalize(text, Normalizer.Form.NFKC).lowercase(Locale.ROOT).replace(Regex("[\\W_]+"), "")

    private fun strictInt(element: JsonElement?): Int? {
        val primitive = element as? JsonPrimitive ?: return null
        if (primitive.isString) return null
        return primitive.intOrNull
    }

    private fun strictDouble(element: JsonElement?): Double? {
        val primitive = element as? JsonPrimitive ?: return null
        if (primitive.isString) return null
        return primitive.doubleOrNull
    }

    // --- image analysis ---------------------------------------------------

    fun analyzeImage(source: File, probe: ProbeInfo): AnalysisResult {
        cloud.requirePurpose("vision")
        val original = BitmapFactory.decodeFile(source.absolutePath)
            ?: throw IllegalStateException("图片无法解码或格式不支持（仅支持 PNG/JPG/WebP 等位图）")
        val jpeg = compressForVision(original)
        original.recycle()
        val raw = cloud.visionChat(
            "vision",
            listOf(ContentPart.Text(IMAGE_PROMPT), ContentPart.Image(jpeg, "image/jpeg")),
            temperature = 0.0,
            maxTokens = 2048,
        )
        val payload = AnalysisJson.parseLooseObject(raw)
        val overall = if (payload != null) parseImageOverall(payload) else null
        val warnings: List<WarningInfo>
        val status: String
        val aggregationStatus: String
        val finalOverall: OverallAnalysis
        if (overall == null) {
            warnings = listOf(WarningInfo("image_analysis_fallback", "图片描述模型返回无法解析，已使用兜底描述"))
            finalOverall = fallbackImageOverall(source, probe)
            status = "partial"
            aggregationStatus = "failed"
        } else {
            warnings = emptyList()
            finalOverall = overall
            status = "ok"
            aggregationStatus = "ok"
        }
        val media = MediaInfo(source.name, null, false, "image")
        val visual = VisualResult(emptyList(), emptyList(), emptyList(), "unavailable")
        val audio = AudioResult(false, emptyList(), emptyList(), "unavailable")
        val speech = SpeechResult(false, emptyList(), emptyList(), "", "", "unavailable")
        val aggregation = AggregationResult(finalOverall, emptyList(), emptyList(), JsonObject(emptyMap()), warnings, aggregationStatus)
        return AnalysisResult(media, visual, audio, speech, aggregation, status, warnings)
    }

    private fun compressForVision(bitmap: Bitmap): ByteArray {
        val maxWidth = 1920
        val scaled = if (bitmap.width > maxWidth && bitmap.width > 0) {
            val height = max(1, (bitmap.height.toFloat() * maxWidth / bitmap.width).toInt())
            Bitmap.createScaledBitmap(bitmap, maxWidth, height, true)
        } else bitmap
        val stream = ByteArrayOutputStream()
        scaled.compress(Bitmap.CompressFormat.JPEG, 85, stream)
        if (scaled !== bitmap) scaled.recycle()
        return stream.toByteArray()
    }

    private fun parseImageOverall(payload: JsonObject): OverallAnalysis? {
        val title = textual(payload, "title", 60)
        val oneLine = textual(payload, "one_line_summary", 80)
        val summary = textual(payload, "summary", AnalysisConfig.AGG_MAX_OVERALL_CHARS)
        if (title.isEmpty() || oneLine.isEmpty() || summary.isEmpty()) return null
        val contentType = textual(payload, "content_type", 40).ifEmpty { "image" }
        return OverallAnalysis(
            source = "model",
            title = title,
            oneLineSummary = oneLine,
            summary = summary,
            contentType = contentType,
            tone = AnalysisJson.cleanStringList(payload["tone"], 6),
            narrativeStructure = emptyList(),
            mainSubjects = imageEntities(payload["main_subjects"]),
            locations = imageEntities(payload["locations"]),
            keywords = AnalysisJson.cleanStringList(payload["keywords"], 12),
            crossModalInsights = emptyList(),
            evidence = OverallEvidence(),
            editingSuggestions = emptyList(),
        )
    }

    private fun imageEntities(value: JsonElement?): List<EntityRef> {
        val raw: List<JsonElement> = when (value) {
            is JsonArray -> value
            is JsonObject, is JsonPrimitive -> listOf(value)
            else -> emptyList()
        }
        val entities = ArrayList<EntityRef>()
        val seen = HashSet<String>()
        for (item in raw) {
            val name: String
            val description: String
            when (item) {
                is JsonPrimitive -> { name = (item.contentOrNullString() ?: "").trim(); description = "" }
                is JsonObject -> {
                    name = (item["name"] as? JsonPrimitive)?.contentOrNullString()?.trim().orEmpty()
                    description = (item["description"] as? JsonPrimitive)?.contentOrNullString()?.trim().orEmpty()
                }
                else -> continue
            }
            if (name.isEmpty() || name in seen) continue
            seen.add(name)
            entities.add(EntityRef(name, description, emptyList()))
            if (entities.size >= 8) break
        }
        return entities
    }

    private fun fallbackImageOverall(source: File, probe: ProbeInfo): OverallAnalysis {
        val fileName = source.name.ifEmpty { "image" }
        val title = source.nameWithoutExtension.ifEmpty { fileName }.take(60)
        val oneLine = "图片素材：" + fileName
        val summary = ("图片素材 " + fileName + "，尺寸 " + probe.width + "×" + probe.height + " 像素。未能从模型返回解析出图片描述。").take(AnalysisConfig.AGG_MAX_OVERALL_CHARS)
        return OverallAnalysis(
            source = "fallback",
            title = title,
            oneLineSummary = oneLine.take(80),
            summary = summary,
            contentType = "image",
            tone = emptyList(),
            narrativeStructure = emptyList(),
            mainSubjects = emptyList(),
            locations = emptyList(),
            keywords = emptyList(),
            crossModalInsights = emptyList(),
            evidence = OverallEvidence(),
            editingSuggestions = emptyList(),
        )
    }

    private fun textual(payload: JsonObject, key: String, limit: Int): String =
        (payload[key] as? JsonPrimitive)?.contentOrNullString()?.trim()?.let { if (it.length > limit) it.take(limit).trim() else it }.orEmpty()

    companion object {
        val IMAGE_PROMPT = "请分析这张图片素材，只输出一个 JSON 对象，不要输出 Markdown 代码围栏或额外说明。\n" +
            "JSON 对象必须包含以下字段：\n" +
            "  \"title\": 字符串，不超过 60 字的标题；\n" +
            "  \"one_line_summary\": 字符串，不超过 80 字的一句话摘要；\n" +
            "  \"summary\": 字符串，不超过 600 字的整体描述；\n" +
            "  \"content_type\": 字符串，内容类型（如摄影照片、插画、海报、截图等）；\n" +
            "  \"tone\": 字符串数组，画面情绪或风格；\n" +
            "  \"keywords\": 字符串数组，标签关键词，最多 12 个；\n" +
            "  \"main_subjects\": 主要主体，字符串数组或 {\"name\": \"...\", \"description\": \"...\"} 数组；\n" +
            "  \"locations\": 场景地点，字符串数组或 {\"name\": \"...\", \"description\": \"...\"} 数组。\n" +
            "请只依据图片内容作答；不要输出时间点、时间段或分镜信息。"
    }
}

/** Helper: content of a JsonPrimitive regardless of whether it is a JSON string or number. */
fun JsonPrimitive.contentOrNullString(): String? = contentOrNull
