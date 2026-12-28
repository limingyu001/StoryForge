package com.storyforge.lite.analysis

import kotlinx.serialization.ExperimentalSerializationApi
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import java.io.File
import kotlin.math.max

fun mergeWarnings(vararg groups: List<WarningInfo>): List<WarningInfo> {
    val merged = ArrayList<WarningInfo>()
    for (group in groups) {
        for (item in group) {
            if (item !in merged) merged.add(item)
        }
    }
    return merged
}

data class WrittenDocuments(
    val detail: JsonObject,
    val index: JsonObject,
    val detailPath: String,
    val indexPath: String,
    val detailSha256: String,
    val indexSha256: String,
    val detailBytes: ByteArray,
    val indexBytes: ByteArray,
)

/** Builds PC-compatible analysis_detail.json (schema 2.0) and search_index.json (schema 1.0). */
object AnalysisDocuments {
    const val DETAIL_FILE = "analysis_detail.json"
    const val INDEX_FILE = "search_index.json"

    fun build(
        result: AnalysisResult,
        bundles: List<SceneBundle>,
        changeRecords: List<VisualChangeRecord>,
        processingMode: String,
        visionModel: String,
        asrModel: String,
        generatedAt: String = AnalysisConfig.nowUtcIso(),
    ): Pair<JsonObject, JsonObject> {
        val detail = buildDetail(result, bundles, changeRecords, processingMode, visionModel, asrModel, generatedAt)
        val index = buildIndex(detail, result)
        return detail to fitIndex(index)
    }

    private fun spanJson(span: TimeSpan): JsonObject = buildJsonObject {
        put("start_ms", span.startMs)
        put("end_ms", span.endMs)
    }

    private fun optionalSpan(span: TimeSpan?): JsonElement =
        if (span == null) JsonNull else spanJson(span)

    private fun warningJson(warning: WarningInfo): JsonObject = buildJsonObject {
        put("code", warning.code)
        if (warning.dimension != null) put("dimension", warning.dimension)
        put("message", warning.message)
        if (warning.count != null) put("count", warning.count)
    }

    private fun warningsJson(warnings: List<WarningInfo>): JsonArray = JsonArray(warnings.map { warningJson(it) })

    private fun stringArray(values: List<String>): JsonArray = JsonArray(values.map { JsonPrimitive(it) })

    private fun frameJson(frame: FrameRecord): JsonObject = buildJsonObject {
        put("timestamp_ms", frame.timestampMs)
        put("file", frame.file?.let { JsonPrimitive(it) } ?: JsonNull)
        put("description", frame.description?.let { JsonPrimitive(it) } ?: JsonNull)
        put("frame_id", frame.frameId)
        put("reason", frame.reason)
        put("change_signal_id", frame.changeSignalId?.let { JsonPrimitive(it) } ?: JsonNull)
        put("requested_ms", frame.requestedMs?.let { JsonPrimitive(it) } ?: JsonNull)
        put("extracted_ms", frame.extractedMs?.let { JsonPrimitive(it) } ?: JsonNull)
        put("approximate", frame.approximate)
        put("near_duplicate_of", frame.nearDuplicateOf?.let { JsonPrimitive(it) } ?: JsonNull)
    }

    private fun signalJson(signal: ChangeSignalRecord): JsonObject = buildJsonObject {
        put("signal_id", signal.signalId)
        put("segment_id", signal.segmentId)
        put("source", signal.source)
        put("peak_ms", signal.peakMs)
        put("span", spanJson(signal.span))
        put("strength", signal.strength)
        put("before_ms", signal.beforeMs?.let { JsonPrimitive(it) } ?: JsonNull)
        put("after_ms", signal.afterMs?.let { JsonPrimitive(it) } ?: JsonNull)
        put("selected_frame_ids", stringArray(signal.selectedFrameIds))
        put("pair_complete", signal.pairComplete)
    }

    private fun utteranceJson(utterance: Utterance): JsonObject = buildJsonObject {
        put("utterance_id", utterance.utteranceId)
        put("span", spanJson(utterance.span))
        put("text", utterance.text)
        put("language", utterance.language)
        put("status", utterance.status)
        put("source_vad_spans", buildJsonArray { utterance.sourceVadSpans.forEach { add(spanJson(it)) } })
        put("padding_ms", utterance.paddingMs)
        put("file", utterance.file?.let { JsonPrimitive(it) } ?: JsonNull)
        put("asr_span", optionalSpan(utterance.asrSpan))
        put("error", utterance.error?.let { JsonPrimitive(it) } ?: JsonNull)
    }

    private fun eventJson(event: SoundEvent): JsonObject = buildJsonObject {
        put("event_id", event.eventId)
        put("span", spanJson(event.span))
        put("label", event.label)
        put("score", event.score)
        put("window_count", event.windowCount)
        put("alternatives", buildJsonArray {
            event.alternatives.forEach { item -> add(buildJsonObject { put("label", item.label); put("score", item.score) }) }
        })
        put("clip_id", JsonNull)
        put("clip_file", JsonNull)
    }

    private fun overallJson(overall: OverallAnalysis): JsonObject = buildJsonObject {
        put("source", overall.source)
        put("title", overall.title)
        put("one_line_summary", overall.oneLineSummary)
        put("summary", overall.summary)
        put("content_type", overall.contentType)
        put("tone", stringArray(overall.tone))
        put("narrative_structure", JsonArray(overall.narrativeStructure.map { it }))
        put("main_subjects", buildJsonArray {
            overall.mainSubjects.forEach { entity ->
                add(buildJsonObject {
                    put("name", entity.name)
                    put("description", entity.description)
                    put("scene_ids", stringArray(entity.sceneIds))
                })
            }
        })
        put("locations", buildJsonArray {
            overall.locations.forEach { entity ->
                add(buildJsonObject {
                    put("name", entity.name)
                    put("description", entity.description)
                    put("scene_ids", stringArray(entity.sceneIds))
                })
            }
        })
        put("keywords", stringArray(overall.keywords))
        put("cross_modal_insights", stringArray(overall.crossModalInsights))
        put("evidence", buildJsonObject {
            put("scene_ids", stringArray(overall.evidence.sceneIds))
            put("change_ids", stringArray(overall.evidence.changeIds))
            put("audio_event_ids", stringArray(overall.evidence.audioEventIds))
            put("utterance_ids", stringArray(overall.evidence.utteranceIds))
        })
        put("editing_suggestions", buildJsonArray {
            overall.editingSuggestions.forEach { suggestion ->
                add(buildJsonObject {
                    put("span", spanJson(suggestion.span))
                    put("suggestion", suggestion.suggestion)
                    put("reason", suggestion.reason)
                })
            }
        })
    }

    private fun buildDetail(
        result: AnalysisResult,
        bundles: List<SceneBundle>,
        changeRecords: List<VisualChangeRecord>,
        processingMode: String,
        visionModel: String,
        asrModel: String,
        generatedAt: String,
    ): JsonObject {
        val aggregation = result.aggregation ?: throw IllegalStateException("缺少跨模态汇总结果，无法生成详细 JSON")
        val media = result.media
        val isImage = media.mediaType == "image"
        val sceneAnalyses = aggregation.sceneSummaries.associateBy { it.sceneId }

        val scenes = bundles.map { bundle ->
            val analysis = sceneAnalyses[bundle.sceneId]
            buildJsonObject {
                put("scene_id", bundle.sceneId)
                put("status", bundle.status)
                put("span", spanJson(bundle.span))
                put("summary", analysis?.summary ?: bundle.visualSummary)
                put("tags", stringArray(analysis?.tags ?: emptyList()))
                put("narrative_role", analysis?.narrativeRole ?: "未知")
                put("cross_modal", stringArray(analysis?.crossModal ?: emptyList()))
                put("highlight", analysis?.highlight ?: false)
                put("visual_change_ids", stringArray(bundle.changes.map { it.changeId }))
                put("audio_event_ids", stringArray(bundle.audioEvents.map { it.eventId }))
                put("utterance_ids", stringArray(bundle.utterances.map { it.utteranceId }))
                put("usable_ranges", buildJsonArray { bundle.usableRanges.forEach { add(spanJson(it)) } })
            }
        }

        val changes = ArrayList<JsonObject>()
        for (bundle in bundles) {
            for (change in bundle.changes) {
                val audioIds = bundle.audioEvents.filter { spansOverlap(change.span, it.span) }.map { it.eventId }
                val utteranceIds = bundle.utterances.filter { spansOverlap(change.span, it.span) }.map { it.utteranceId }
                changes.add(buildJsonObject {
                    put("change_id", change.changeId)
                    put("scene_id", change.sceneId)
                    put("span", spanJson(change.span))
                    put("description", change.description)
                    put("frame_ids", stringArray(change.frameIds))
                    put("confidence", change.confidence?.let { JsonPrimitive(it) } ?: JsonNull)
                    put("audio_event_ids", stringArray(audioIds))
                    put("utterance_ids", stringArray(utteranceIds))
                })
            }
        }

        val visualSegments = result.visual.segments.map { segment ->
            val changeIds = changes.filter { (it["scene_id"] as? JsonPrimitive)?.content == segment.segmentId }
                .mapNotNull { (it["change_id"] as? JsonPrimitive)?.content }
            buildJsonObject {
                put("segment_id", segment.segmentId)
                put("scene_id", segment.segmentId)
                put("status", segment.status)
                put("span", spanJson(segment.span))
                put("summary", segment.summary)
                put("frames", buildJsonArray { segment.frames.forEach { add(frameJson(it)) } })
                put("change_ids", stringArray(changeIds))
            }
        }

        val allFrames = result.visual.segments.flatMap { it.frames }
        val signals = result.visual.changeSignals
        val frameCounts = buildJsonObject {
            put("frames_total", allFrames.size)
            put("frames_anchor", allFrames.count { it.reason == "anchor" })
            put("frames_change", allFrames.count { it.reason == "change" })
            put("frames_representative", allFrames.count { it.reason == "representative" })
            put("signals_total", signals.size)
            put("signals_pair_complete", signals.count { it.pairComplete })
            put("signals_single_frame", signals.count { it.selectedFrameIds.size == 1 })
            put("signals_without_frames", signals.count { it.selectedFrameIds.isEmpty() })
        }

        val moments = aggregation.keyMoments.mapIndexed { index, moment ->
            buildJsonObject {
                put("moment_id", moment.momentId)
                put("span", spanJson(moment.span))
                put("title", moment.title)
                put("description", moment.description)
                put("reason", moment.reason)
                put("scene_id", moment.sceneId?.let { JsonPrimitive(it) } ?: JsonNull)
                put("modalities", stringArray(moment.modalities))
                put("detail_ref", "/key_moments/" + index)
            }
        }

        data class Timed(val span: TimeSpan, val type: String, val id: String, val json: JsonObject)
        val timelineEntries = ArrayList<Timed>()
        scenes.forEach { scene ->
            val span = spanOf(scene["span"])
            timelineEntries.add(
                Timed(span, "scene", scene.strValue("scene_id"), buildJsonObject {
                    put("type", "scene")
                    put("id", scene.strValue("scene_id"))
                    put("span", spanJson(span))
                    put("summary", scene.strValue("summary").take(120))
                }),
            )
        }
        changes.forEach { change ->
            val span = spanOf(change["span"])
            timelineEntries.add(
                Timed(span, "visual_change", change.strValue("change_id"), buildJsonObject {
                    put("type", "visual_change")
                    put("id", change.strValue("change_id"))
                    put("span", spanJson(span))
                    put("summary", change.strValue("description").take(80))
                }),
            )
        }
        result.audio.events.forEach { event ->
            timelineEntries.add(
                Timed(event.span, "audio_event", event.eventId, buildJsonObject {
                    put("type", "audio_event")
                    put("id", event.eventId)
                    put("span", spanJson(event.span))
                    put("label", event.label)
                }),
            )
        }
        result.speech.utterances.forEach { utterance ->
            timelineEntries.add(
                Timed(utterance.span, "utterance", utterance.utteranceId, buildJsonObject {
                    put("type", "utterance")
                    put("id", utterance.utteranceId)
                    put("span", spanJson(utterance.span))
                    put("text", utterance.text.take(200))
                }),
            )
        }
        moments.forEach { moment ->
            val span = spanOf(moment["span"])
            timelineEntries.add(
                Timed(span, "key_moment", moment.strValue("moment_id"), buildJsonObject {
                    put("type", "key_moment")
                    put("id", moment.strValue("moment_id"))
                    put("span", spanJson(span))
                    put("title", moment.strValue("title"))
                }),
            )
        }
        timelineEntries.sortWith(compareBy({ it.span.startMs }, { it.type }, { it.id }))
        val timeline = JsonArray(timelineEntries.map { it.json })

        val warnings = mergeWarnings(result.warnings, result.audio.warnings, result.speech.warnings, aggregation.warnings)
        val meta = buildJsonObject {
            put("source_video", media.sourceVideoName)
            put("processing_mode", processingMode)
            put("duration_ms", if (isImage) JsonNull else (media.durationMs?.let { JsonPrimitive(it) } ?: JsonNull))
            put("has_audio", if (isImage) false else media.hasAudio)
            put("status", result.status)
            put("analyzed_at_utc", generatedAt)
            put("models", buildJsonObject {
                if (isImage) {
                    put("vision", visionModel)
                } else {
                    put("visual", visionModel)
                    put("vad", "silero-vad-onnx")
                    put("asr", asrModel)
                    put("aggregation", visionModel)
                }
            })
            put("time_basis", buildJsonObject {
                if (!isImage) {
                    put("visual", "sampled_frame")
                    put("audio", "sed_window")
                    put("speech", "vad_utterance")
                }
            })
            put("settings", buildJsonObject {
                if (!isImage) {
                    put("scan_interval_ms", AnalysisConfig.SCAN_INTERVAL_MS)
                    put("frame_interval_ms", AnalysisConfig.FRAME_INTERVAL_MS)
                    put("max_frames_per_segment", AnalysisConfig.MAX_FRAMES_PER_SEGMENT)
                    put("change_min_span_ms", AnalysisConfig.CHANGE_MIN_SPAN_MS)
                    put("change_peak_min_gap_ms", AnalysisConfig.CHANGE_PEAK_MIN_GAP_MS)
                    put("vad_threshold", AnalysisConfig.VAD_THRESHOLD)
                    put("vad_min_speech_ms", AnalysisConfig.VAD_MIN_SPEECH_MS)
                    put("asr_language", AnalysisConfig.SPEECH_LANGUAGE)
                }
                put("search_index_max_bytes", AnalysisConfig.SEARCH_INDEX_MAX_BYTES)
            })
            put("warnings", warningsJson(warnings))
            if (isImage) put("media_type", "image")
        }

        val audioWarnings = result.audio.warnings.map { warningJson(it) }
        val speechWarnings = result.speech.warnings.map { warningJson(it) }
        return buildJsonObject {
            put("schema_version", AnalysisConfig.DETAIL_SCHEMA)
            put("time_unit", "ms")
            put("meta", meta)
            put("overall", overallJson(aggregation.overall))
            put("scenes", JsonArray(scenes))
            put("dimensions", buildJsonObject {
                put("visual", buildJsonObject {
                    put("segments", JsonArray(visualSegments))
                    put("changes", JsonArray(changes))
                    put("change_signals", buildJsonArray { result.visual.changeSignals.forEach { add(signalJson(it)) } })
                    put("sampling", frameCounts)
                    put("excluded_ranges", buildJsonArray {
                        result.visual.excludedRanges.forEach { item ->
                            add(buildJsonObject {
                                put("span", spanJson(item.span))
                                put("reason", item.reason)
                                put("reasons", stringArray(item.reasons))
                            })
                        }
                    })
                })
                put("audio", buildJsonObject {
                    put("status", result.audio.status)
                    put("events", buildJsonArray { result.audio.events.forEach { add(eventJson(it)) } })
                    put("speech_ranges", buildJsonArray { result.speech.vadRanges.forEach { add(spanJson(it)) } })
                    put("clips", buildJsonArray {
                        result.audio.clips.forEach { clip ->
                            add(buildJsonObject {
                                put("clip_id", clip.clipId)
                                put("event_id", clip.eventId)
                                put("trim_span", spanJson(clip.trimSpan))
                                put("file", clip.file?.let { JsonPrimitive(it) } ?: JsonNull)
                            })
                        }
                    })
                    put("warnings", JsonArray(audioWarnings))
                })
                put("speech", buildJsonObject {
                    put("status", result.speech.status)
                    put("language_requested", result.speech.languageRequested)
                    put("utterances", buildJsonArray { result.speech.utterances.forEach { add(utteranceJson(it)) } })
                    put("transcript", buildJsonObject {
                        put("language", result.speech.languageRequested)
                        put("text", result.speech.transcript)
                        put("utterance_ids", stringArray(result.speech.utterances.map { it.utteranceId }))
                    })
                    put("warnings", JsonArray(speechWarnings))
                })
            })
            put("key_moments", JsonArray(moments))
            put("timeline", timeline)
        }
    }

    private fun buildIndex(detail: JsonObject, result: AnalysisResult): JsonObject {
        val aggregation = result.aggregation ?: throw IllegalStateException("缺少跨模态汇总结果")
        val media = result.media
        val isImage = media.mediaType == "image"
        val meta = detail["meta"] as? JsonObject ?: JsonObject(emptyMap())
        val overall = detail["overall"] as? JsonObject ?: JsonObject(emptyMap())
        val scenes = detail["scenes"] as? JsonArray ?: JsonArray(emptyList())
        val keyMoments = detail["key_moments"] as? JsonArray ?: JsonArray(emptyList())
        val dimensions = detail["dimensions"] as? JsonObject ?: JsonObject(emptyMap())
        val speech = dimensions["speech"] as? JsonObject ?: JsonObject(emptyMap())
        val audio = dimensions["audio"] as? JsonObject ?: JsonObject(emptyMap())
        val utterances = speech["utterances"] as? JsonArray ?: JsonArray(emptyList())

        val indexOverall = buildJsonObject {
            put("title", overall.strValue("title"))
            put("one_line_summary", overall.strValue("one_line_summary"))
            put("content_type", overall.strValue("content_type").ifEmpty { "unknown" })
            put("tone", stringArray(cleanStringValues(overall["tone"], 6)))
            put("keywords", stringArray(cleanStringValues(overall["keywords"], 12)))
            put("main_subjects", indexedEntities(overall["main_subjects"]))
            put("locations", indexedEntities(overall["locations"]))
            if (isImage) put("summary", overall.strValue("summary"))
        }

        val indexScenes = buildJsonArray {
            scenes.forEachIndexed { index, element ->
                val scene = element as? JsonObject ?: return@forEachIndexed
                add(buildJsonObject {
                    put("scene_id", scene.strValue("scene_id"))
                    put("status", scene.strValue("status"))
                    put("span", scene["span"] ?: JsonNull)
                    put("summary", scene.strValue("summary"))
                    put("tags", stringArray(cleanStringValues(scene["tags"], Int.MAX_VALUE)))
                    put("narrative_role", scene.strValue("narrative_role"))
                    put("highlight", scene["highlight"] ?: JsonPrimitive(false))
                    put("detail_ref", "/scenes/" + index)
                })
            }
        }
        val indexMoments = buildJsonArray {
            keyMoments.forEachIndexed { index, element ->
                val moment = element as? JsonObject ?: return@forEachIndexed
                add(buildJsonObject {
                    put("moment_id", moment.strValue("moment_id"))
                    put("span", moment["span"] ?: JsonNull)
                    put("title", moment.strValue("title"))
                    put("reason", moment.strValue("reason"))
                    put("scene_id", moment["scene_id"] ?: JsonNull)
                    put("detail_ref", "/key_moments/" + index)
                })
            }
        }
        val transcriptOutline = buildJsonArray {
            indexScenes.forEachIndexed { index, element ->
                val indexScene = element as? JsonObject ?: return@forEachIndexed
                val source = scenes.getOrNull(index) as? JsonObject ?: return@forEachIndexed
                val utteranceIds = cleanStringValues(source["utterance_ids"], Int.MAX_VALUE)
                if (utteranceIds.isEmpty()) return@forEachIndexed
                add(buildJsonObject {
                    put("scene_id", indexScene.strValue("scene_id"))
                    put("span", indexScene["span"] ?: JsonNull)
                    put("gist", indexScene.strValue("summary"))
                    put("utterance_ids", stringArray(utteranceIds))
                })
            }
        }
        val stats = buildJsonObject {
            put("scene_count", scenes.size)
            put("utterance_count", utterances.size)
            put("audio_event_count", (audio["events"] as? JsonArray)?.size ?: 0)
            put("key_moment_count", indexMoments.size)
        }
        val truncated = buildJsonObject {
            put("scenes", false)
            put("transcript", false)
            put("facets", false)
            put("overall", false)
            put("key_moments", false)
        }
        return buildJsonObject {
            put("schema_version", AnalysisConfig.INDEX_SCHEMA)
            put("time_unit", "ms")
            if (isImage) put("media_type", "image")
            put("detail_file", DETAIL_FILE)
            put("detail_ref_format", "json_pointer")
            put("lookup_hint", "python -m storyforge.lookup --index <this file> --scene <scene_id>")
            put("source_video", meta.strValue("source_video"))
            put("duration_ms", meta["duration_ms"] ?: JsonNull)
            put("status", meta.strValue("status"))
            put("generated_at_utc", meta.strValue("analyzed_at_utc"))
            put("warnings", meta["warnings"] ?: JsonArray(emptyList()))
            put("truncated", truncated)
            put("overall", indexOverall)
            put("scenes", indexScenes)
            put("key_moments", indexMoments)
            put("facets", aggregation.facets)
            put("transcript_outline", transcriptOutline)
            put("stats", stats)
        }
    }

    private fun cleanStringValues(element: JsonElement?, limit: Int): List<String> {
        val array = element as? JsonArray ?: return emptyList()
        val result = ArrayList<String>()
        for (item in array) {
            val text = (item as? JsonPrimitive)?.takeIf { it.isString }?.content?.trim() ?: continue
            if (text.isEmpty()) continue
            result.add(text)
            if (result.size >= limit) break
        }
        return result
    }

    private fun indexedEntities(element: JsonElement?): JsonArray {
        val array = element as? JsonArray ?: return JsonArray(emptyList())
        val result = ArrayList<JsonObject>()
        for (item in array) {
            val entity = item as? JsonObject ?: continue
            result.add(buildJsonObject {
                put("name", entity.strValue("name"))
                put("scene_ids", stringArray(cleanStringValues(entity["scene_ids"], 5)))
            })
            if (result.size >= 8) break
        }
        return JsonArray(result)
    }

    // --- deterministic index budget trimming (port of indexing.fit_index) ---

    private fun measure(index: JsonObject): Int = AnalysisJson.measureCompactBytes(index)

    private fun withTruncated(index: JsonObject, key: String): JsonObject {
        val truncated = (index["truncated"] as? JsonObject ?: JsonObject(emptyMap())).toMutableMap()
        truncated[key] = JsonPrimitive(true)
        val map = index.toMutableMap()
        map["truncated"] = JsonObject(truncated)
        return JsonObject(map)
    }

    private fun addTruncatedWarning(index: JsonObject): JsonObject {
        val warning = buildJsonObject {
            put("code", "index_truncated")
            put("dimension", "output")
            put("message", "索引超过预算，已确定性裁剪；完整内容见 analysis_detail.json")
            put("count", 1)
        }
        val current = (index["warnings"] as? JsonArray)?.toMutableList() ?: ArrayList()
        if (warning !in current) current.add(warning)
        val map = index.toMutableMap()
        map["warnings"] = JsonArray(current)
        return JsonObject(map)
    }

    private fun trimFacets(index: JsonObject): JsonObject {
        val facets = (index["facets"] as? JsonObject) ?: return index
        val newFacets = buildJsonObject {
            for ((key, value) in facets) {
                val items = value as? JsonArray
                if (items != null) {
                    put(key, JsonArray(items.take(8).map { element ->
                        val item = element as? JsonObject ?: return@map element
                        val copyMap = item.toMutableMap()
                        copyMap["scene_ids"] = JsonArray((copyMap["scene_ids"] as? JsonArray ?: JsonArray(emptyList())).take(3))
                        JsonObject(copyMap)
                    }))
                } else {
                    put(key, value)
                }
            }
        }
        val map = index.toMutableMap()
        map["facets"] = newFacets
        return withTruncated(JsonObject(map), "facets")
    }

    private fun trimTranscript(index: JsonObject): JsonObject {
        val outline = index["transcript_outline"] as? JsonArray ?: return index
        val updated = outline.map { element ->
            val item = element as? JsonObject ?: return@map element
            val map = item.toMutableMap()
            map["gist"] = JsonPrimitive(item.strValue("gist").take(60))
            JsonObject(map)
        }
        val map = index.toMutableMap()
        map["transcript_outline"] = JsonArray(updated)
        return withTruncated(JsonObject(map), "transcript")
    }

    private fun trimKeyMoments(index: JsonObject): JsonObject {
        val map = index.toMutableMap()
        map["key_moments"] = JsonArray((index["key_moments"] as? JsonArray ?: JsonArray(emptyList())).take(8))
        return withTruncated(JsonObject(map), "key_moments")
    }

    private fun trimSceneText(index: JsonObject): JsonObject {
        val scenes = index["scenes"] as? JsonArray ?: return index
        val updated = scenes.map { element ->
            val scene = element as? JsonObject ?: return@map element
            val map = scene.toMutableMap()
            map["tags"] = JsonArray((scene["tags"] as? JsonArray ?: JsonArray(emptyList())).take(3))
            map["summary"] = JsonPrimitive(scene.strValue("summary").take(60))
            JsonObject(map)
        }
        val map = index.toMutableMap()
        map["scenes"] = JsonArray(updated)
        return withTruncated(JsonObject(map), "scenes")
    }

    private fun skeletonScenes(index: JsonObject): JsonObject {
        val scenes = index["scenes"] as? JsonArray ?: return index
        val updated = scenes.map { element ->
            val scene = element as? JsonObject ?: return@map element
            buildJsonObject {
                put("scene_id", scene["scene_id"] ?: JsonNull)
                put("status", scene["status"] ?: JsonNull)
                put("span", scene["span"] ?: JsonNull)
                put("detail_ref", scene["detail_ref"] ?: JsonNull)
            }
        }
        val map = index.toMutableMap()
        map["scenes"] = JsonArray(updated)
        return withTruncated(JsonObject(map), "scenes")
    }

    private fun subsetScenes(index: JsonObject, limit: Int): JsonObject {
        val scenes = index["scenes"] as? JsonArray ?: return index
        if (scenes.size <= limit) return index
        val keep = sortedSetOf(0, scenes.size - 1)
        val moments = (index["key_moments"] as? JsonArray ?: JsonArray(emptyList())).take(8)
        for (momentElement in moments) {
            val moment = momentElement as? JsonObject ?: continue
            val sceneId = moment.strValue("scene_id")
            for (position in scenes.indices) {
                val scene = scenes[position] as? JsonObject ?: continue
                if (scene.strValue("scene_id") == sceneId) {
                    keep.add(position)
                    break
                }
            }
        }
        val remaining = max(0, limit - keep.size)
        if (remaining > 0) {
            val step = max(1, (scenes.size - 1) / max(1, remaining))
            var position = 0
            while (position < scenes.size && keep.size < limit) {
                keep.add(position)
                position += step
            }
        }
        val updated = scenes.filterIndexed { position, _ -> position in keep }
        val map = index.toMutableMap()
        map["scenes"] = JsonArray(updated)
        return withTruncated(JsonObject(map), "scenes")
    }

    private fun trimOverall(index: JsonObject): JsonObject {
        val overall = index["overall"] as? JsonObject ?: return index
        val map = overall.toMutableMap()
        if (map.containsKey("summary")) map["summary"] = JsonPrimitive(overall.strValue("summary").take(300))
        map["tone"] = JsonArray((overall["tone"] as? JsonArray ?: JsonArray(emptyList())).take(4))
        map["keywords"] = JsonArray((overall["keywords"] as? JsonArray ?: JsonArray(emptyList())).take(8))
        map["main_subjects"] = JsonArray((overall["main_subjects"] as? JsonArray ?: JsonArray(emptyList())).take(5))
        map["locations"] = JsonArray((overall["locations"] as? JsonArray ?: JsonArray(emptyList())).take(5))
        val root = index.toMutableMap()
        root["overall"] = JsonObject(map)
        return withTruncated(JsonObject(root), "overall")
    }

    fun fitIndex(original: JsonObject): JsonObject {
        var index = Json.parseToJsonElement(original.toString()) as JsonObject
        val limit = max(1, AnalysisConfig.SEARCH_INDEX_MAX_BYTES - 1)
        if (measure(index) <= limit) return index
        index = addTruncatedWarning(index)
        index = trimFacets(index)
        if (measure(index) <= limit) return index
        index = trimTranscript(index)
        if (measure(index) <= limit) return index
        index = trimKeyMoments(index)
        if (measure(index) <= limit) return index
        index = trimSceneText(index)
        if (measure(index) <= limit) return index
        index = skeletonScenes(index)
        if (measure(index) <= limit) return index
        index = subsetScenes(index, max(4, AnalysisConfig.INDEX_MAX_SCENES))
        if (measure(index) <= limit) return index
        index = withTruncated(JsonObject(index.toMutableMap().apply { put("transcript_outline", JsonArray(emptyList())) }), "transcript")
        if (measure(index) <= limit) return index
        index = trimFacetItems(index, 4)
        index = trimKeyMoments(index, 4)
        if (measure(index) <= limit) return index
        index = emptyFacets(index)
        if (measure(index) <= limit) return index
        index = trimOverall(index)
        if (measure(index) <= limit) return index
        if (measure(index) > limit) throw RuntimeException("search_index.json 无法压缩到预算内")
        return index
    }

    private fun trimFacetItems(index: JsonObject, count: Int): JsonObject {
        val facets = index["facets"] as? JsonObject ?: return index
        val newFacets = buildJsonObject {
            for ((key, value) in facets) {
                val items = value as? JsonArray
                put(key, if (items != null) JsonArray(items.take(count)) else value)
            }
        }
        val map = index.toMutableMap()
        map["facets"] = newFacets
        return withTruncated(JsonObject(map), "facets")
    }

    private fun trimKeyMoments(index: JsonObject, count: Int): JsonObject {
        val map = index.toMutableMap()
        map["key_moments"] = JsonArray((index["key_moments"] as? JsonArray ?: JsonArray(emptyList())).take(count))
        return withTruncated(JsonObject(map), "key_moments")
    }

    private fun emptyFacets(index: JsonObject): JsonObject {
        val facets = index["facets"] as? JsonObject ?: return index
        val newFacets = buildJsonObject {
            for (key in facets.keys) put(key, JsonArray(emptyList()))
        }
        val map = index.toMutableMap()
        map["facets"] = newFacets
        return withTruncated(JsonObject(map), "facets")
    }

    // --- serialization ----------------------------------------------------

    @OptIn(ExperimentalSerializationApi::class)
    private val prettyJson = Json {
        prettyPrint = true
        prettyPrintIndent = "  "
    }

    fun writeDocuments(runDir: File, detail: JsonObject, index: JsonObject): WrittenDocuments {
        runDir.mkdirs()
        val detailText = prettyJson.encodeToString(JsonElement.serializer(), detail) + "\n"
        val indexText = index.toString() + "\n"
        val detailBytes = detailText.toByteArray(Charsets.UTF_8)
        val indexBytes = indexText.toByteArray(Charsets.UTF_8)
        if (indexBytes.size > AnalysisConfig.SEARCH_INDEX_MAX_BYTES) {
            throw RuntimeException("search_index.json 为 " + indexBytes.size + " 字节，超过 " + AnalysisConfig.SEARCH_INDEX_MAX_BYTES + " 字节预算")
        }
        val detailFile = File(runDir, DETAIL_FILE)
        val indexFile = File(runDir, INDEX_FILE)
        AnalysisJson.writeAtomically(detailFile, detailBytes)
        AnalysisJson.writeAtomically(indexFile, indexBytes)
        return WrittenDocuments(
            detail = detail,
            index = index,
            detailPath = DETAIL_FILE,
            indexPath = INDEX_FILE,
            detailSha256 = AnalysisJson.sha256Hex(detailBytes),
            indexSha256 = AnalysisJson.sha256Hex(indexBytes),
            detailBytes = detailBytes,
            indexBytes = indexBytes,
        )
    }

    private fun spanOf(element: JsonElement?): TimeSpan {
        val obj = element as? JsonObject ?: return TimeSpan(0, 0)
        val start = (obj["start_ms"] as? JsonPrimitive)?.content?.toIntOrNull() ?: 0
        val end = (obj["end_ms"] as? JsonPrimitive)?.content?.toIntOrNull() ?: 0
        return TimeSpan(start, end)
    }
}

fun JsonObject.strValue(key: String): String {
    val primitive = this[key] as? JsonPrimitive ?: return ""
    if (!primitive.isString) return ""
    return primitive.content
}
