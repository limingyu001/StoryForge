package com.storyforge.lite.editing

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import kotlin.math.roundToInt
import kotlin.math.sqrt

/**
 * P12 transitions: schema 1.7 `sequences[].transitions[]` data model, catalog, validation and
 * pure curve math shared by editing and export. The data structure fully describes the video
 * cross dissolve (type / duration / alignment / curve) even though preview intentionally keeps a
 * hard cut; only export renders it. Audio crossfade is also rendered on the export side.
 */
object TransitionSupport {
    const val TRANSITION_ID_PATTERN_TEXT = "^(trn)_[a-f0-9]{12}$"
    val TRANSITION_ID_PATTERN = Regex(TRANSITION_ID_PATTERN_TEXT)
    val ALIGNMENTS = listOf("center", "start", "end")

    data class TransitionSpec(
        val type: String,
        val label: String,
        val description: String,
        val trackTypes: Set<String>,
        val rendererKind: String,
        val defaultDurationMs: Int,
        val minDurationMs: Int,
        val maxDurationMs: Int,
        val defaultAlignment: String,
        val alignments: List<String>,
        val curveOptions: List<Pair<String, String>>,
        val defaultCurve: String,
    )

    val CROSS_DISSOLVE = TransitionSpec(
        type = "cross_dissolve",
        label = "交叉叠化",
        description = "前后画面按透明度交叉混合。",
        trackTypes = setOf("video"),
        rendererKind = "dissolve",
        defaultDurationMs = 500,
        minDurationMs = 100,
        maxDurationMs = 5000,
        defaultAlignment = "center",
        alignments = ALIGNMENTS,
        curveOptions = listOf("linear" to "线性", "ease_in_out" to "缓入缓出"),
        defaultCurve = "linear",
    )

    val AUDIO_CROSSFADE = TransitionSpec(
        type = "audio_crossfade",
        label = "音频交叉淡化",
        description = "两段音频在切点附近交叉淡入淡出。",
        trackTypes = setOf("audio"),
        rendererKind = "audio_crossfade",
        defaultDurationMs = 250,
        minDurationMs = 50,
        maxDurationMs = 10000,
        defaultAlignment = "center",
        alignments = ALIGNMENTS,
        curveOptions = listOf("linear" to "线性", "equal_power" to "等功率"),
        defaultCurve = "equal_power",
    )

    val SPECS: Map<String, TransitionSpec> = linkedMapOf(
        CROSS_DISSOLVE.type to CROSS_DISSOLVE,
        AUDIO_CROSSFADE.type to AUDIO_CROSSFADE,
    )

    data class ItemRef(
        val id: String,
        val trackId: String,
        val kind: String,
        val startMs: Int,
        val endMs: Int,
    )

    data class TransitionInfo(
        val id: String,
        val trackId: String,
        val fromItemId: String,
        val toItemId: String,
        val type: String,
        val durationMs: Int,
        val alignment: String,
        val curve: String,
        val params: JsonObject,
    ) {
        val spec: TransitionSpec? get() = SPECS[type]
    }

    fun specFor(type: String): TransitionSpec? = SPECS[type]

    fun defaultTypeForTrack(trackType: String): String =
        if (trackType == "audio") AUDIO_CROSSFADE.type else CROSS_DISSOLVE.type

    fun defaultCurve(type: String): String = specFor(type)?.defaultCurve ?: "linear"

    fun normalizeParams(type: String, params: JsonObject?): JsonObject {
        val spec = specFor(type) ?: return params ?: JsonObject(emptyMap())
        val merged = LinkedHashMap<String, JsonElement>()
        params?.forEach { (key, value) -> merged[key] = value }
        if (!merged.containsKey("curve")) merged["curve"] = JsonPrimitive(spec.defaultCurve)
        return JsonObject(merged)
    }

    fun parse(element: JsonElement?): TransitionInfo? {
        val obj = element as? JsonObject ?: return null
        val id = obj.strVal("id") ?: return null
        val trackId = obj.strVal("track_id") ?: return null
        val fromItemId = obj.strVal("from_item_id") ?: return null
        val toItemId = obj.strVal("to_item_id") ?: return null
        val type = obj.strVal("type") ?: return null
        val durationMs = obj.intVal("duration_ms") ?: return null
        val alignment = obj.strVal("alignment") ?: "center"
        val params = obj.objVal("params") ?: JsonObject(emptyMap())
        val curve = params.strVal("curve") ?: defaultCurve(type)
        return TransitionInfo(id, trackId, fromItemId, toItemId, type, durationMs, alignment, curve, params)
    }

    fun parseList(sequence: JsonObject?): List<TransitionInfo> =
        (sequence?.arrVal("transitions") ?: JsonArray(emptyList()))
            .mapNotNull { parse(it) }

    /** PC transition_window: [cut - before, cut + after] rounded to ms. */
    fun window(transition: TransitionInfo, cutMs: Int): Pair<Int, Int> {
        val duration = transition.durationMs.coerceAtLeast(1)
        val before = when (transition.alignment) {
            "center" -> duration / 2.0
            "end" -> duration.toDouble()
            else -> 0.0
        }
        val after = when (transition.alignment) {
            "center" -> duration / 2.0
            "end" -> 0.0
            else -> duration.toDouble()
        }
        return (cutMs - before).roundToInt() to (cutMs + after).roundToInt()
    }

    /** PC dissolve/ease_in_out curve (smoothstep) for video cross dissolve. */
    fun dissolveProgress(curve: String, rawProgress: Double): Double {
        val t = rawProgress.coerceIn(0.0, 1.0)
        return if (curve == "ease_in_out") {
            (t * t * (3.0 - 2.0 * t)).coerceIn(0.0, 1.0)
        } else {
            t
        }
    }

    /** PC audio_mix transition curve for one clip inside the transition window. */
    fun audioCrossfadeFactor(curve: String, rawProgress: Double, incoming: Boolean): Double {
        val p = rawProgress.coerceIn(0.0, 1.0)
        return if (curve == "equal_power") {
            sqrt(if (incoming) p else 1.0 - p)
        } else {
            if (incoming) p else 1.0 - p
        }
    }

    fun validateShape(element: JsonElement?, label: String): List<String> {
        val issues = ArrayList<String>()
        if (element !is JsonObject) {
            issues.add("$label 必须为对象")
            return issues
        }
        val id = element.strVal("id")
        if (id == null) {
            issues.add("$label.id 必须为字符串")
        } else if (!TRANSITION_ID_PATTERN.matches(id)) {
            issues.add("$label.id 非法：$id")
        }
        if (element.strVal("track_id").isNullOrBlank()) issues.add("$label.track_id 缺失或非法")
        if (element.strVal("from_item_id").isNullOrBlank()) issues.add("$label.from_item_id 缺失或非法")
        if (element.strVal("to_item_id").isNullOrBlank()) issues.add("$label.to_item_id 缺失或非法")
        val type = element.strVal("type")
        if (type.isNullOrBlank()) {
            issues.add("$label.type 缺失或非法")
        }
        val spec = type?.let { specFor(it) }
        if (type != null && spec == null) issues.add("不支持的转场类型：$type")
        val duration = element.intVal("duration_ms")
        if (duration == null || duration <= 0) {
            issues.add("$label.duration_ms 必须为正整数")
        } else if (spec != null && (duration < spec.minDurationMs || duration > spec.maxDurationMs)) {
            issues.add("$label.duration_ms 需在 ${spec.minDurationMs}–${spec.maxDurationMs} ms 之间")
        }
        val alignment = element.strVal("alignment")
        if (alignment == null) {
            if (element.containsKey("alignment") && element["alignment"] !is JsonNull) {
                issues.add("$label.alignment 必须为字符串")
            } else {
                issues.add("$label.alignment 缺失")
            }
        } else {
            if (alignment !in ALIGNMENTS) issues.add("$label.alignment 非法：$alignment")
            if (spec != null && alignment !in spec.alignments) issues.add("$label.alignment 不合法：$alignment")
        }
        when (val paramsElement = element["params"]) {
            null -> Unit
            is JsonObject -> {
                if (spec != null) {
                    val allowed = spec.curveOptions.map { it.first }.toSet()
                    for ((name, valueElement) in paramsElement) {
                        if (name != "curve") {
                            issues.add("转场 $type 不支持参数 $name")
                            continue
                        }
                        val value = (valueElement as? JsonPrimitive)?.takeIf { it.isString }?.content
                        if (value == null) {
                            issues.add("$label.params.curve 必须是字符串")
                        } else if (value !in allowed) {
                            issues.add("$label.params.curve 取值不合法：$value")
                        }
                    }
                }
            }
            is JsonNull -> issues.add("$label.params 必须为对象")
            else -> issues.add("$label.params 必须为对象")
        }
        if (element.strVal("created_at").isNullOrBlank()) issues.add("$label.created_at 缺失或非法")
        return issues
    }

    /** Full document-level validation for `sequences[].transitions` (shape + cut relations). */
    fun validateList(
        element: JsonElement?,
        trackTypes: Map<String, String>,
        items: Map<String, ItemRef>,
    ): List<String> {
        if (element == null) return emptyList()
        if (element is JsonNull) return emptyList()
        val array = element as? JsonArray
        if (array == null) return listOf("transitions 必须是数组")
        val issues = ArrayList<String>()
        val ids = HashSet<String>()
        val pairs = HashSet<Pair<String, String>>()
        for ((index, entry) in array.withIndex()) {
            val label = "transitions[$index]"
            if (entry !is JsonObject) {
                issues.add("$label 必须为对象")
                continue
            }
            issues.addAll(validateShape(entry, label))
            val id = entry.strVal("id") ?: ""
            if (id.isNotEmpty() && !ids.add(id)) issues.add("转场 id 重复：$id")
            val trackId = entry.strVal("track_id") ?: ""
            val fromId = entry.strVal("from_item_id") ?: ""
            val toId = entry.strVal("to_item_id") ?: ""
            val type = entry.strVal("type") ?: ""
            val trackType = trackTypes[trackId]
            if (trackType == null) {
                issues.add("$label 引用的轨道不存在：$trackId")
            } else {
                val spec = specFor(type)
                if (spec != null && trackType !in spec.trackTypes) {
                    issues.add("转场 $type 不能用在 $trackType 轨：$id")
                }
            }
            val from = items[fromId]
            val to = items[toId]
            if (from == null || to == null) {
                issues.add("$label 引用的片段不存在：$id")
                continue
            }
            if (from.kind != "clip" || to.kind != "clip") {
                issues.add("转场两端必须是片段：$id")
            }
            if (from.trackId != to.trackId || (trackId.isNotEmpty() && from.trackId != trackId)) {
                issues.add("转场两端必须在同一轨道：$id")
            }
            if (from.endMs != to.startMs) {
                val gap = to.startMs - from.endMs
                val relation = if (gap > 0) "空隙 ${gap}ms" else "重叠 ${kotlin.math.abs(gap)}ms"
                issues.add("转场两端必须首尾相接：$id 之间有$relation")
            }
            val duration = entry.intVal("duration_ms") ?: 0
            val fromDuration = from.endMs - from.startMs
            val toDuration = to.endMs - to.startMs
            if (duration > fromDuration || duration > toDuration) {
                issues.add("转场时长不能超过相邻片段时长：$id")
            }
            val pair = fromId to toId
            if (!pairs.add(pair)) issues.add("同一对切点只能有一个转场：$id")
        }
        return issues
    }

    /**
     * Drops invalid transitions and clamps durations after structural edits (delete / trim / split /
     * move / reorder), so the document stays valid without silently keeping dangling cuts.
     */
    fun reconcile(sequence: JsonObject): JsonObject {
        val raw = sequence["transitions"] ?: return sequence
        if (raw !is JsonArray || raw.isEmpty()) return sequence
        val tracks = (sequence.arrVal("tracks") ?: JsonArray(emptyList()))
            .mapNotNull { it as? JsonObject }
        val trackById = tracks.associateBy { it.strVal("id") ?: "" }
        val itemById = HashMap<String, Pair<String, JsonObject>>()
        val tracksByType = HashMap<String, String>()
        for (track in tracks) {
            val trackId = track.strVal("id") ?: continue
            tracksByType[trackId] = track.strVal("type") ?: ""
            for (item in track.arrVal("items") ?: JsonArray(emptyList())) {
                val obj = item as? JsonObject ?: continue
                val id = obj.strVal("id") ?: continue
                itemById[id] = trackId to obj
            }
        }
        val kept = ArrayList<JsonObject>()
        val pairs = HashSet<Pair<String, String>>()
        for (entry in raw) {
            val transition = entry as? JsonObject ?: continue
            val id = transition.strVal("id") ?: continue
            val trackId = transition.strVal("track_id") ?: continue
            val fromId = transition.strVal("from_item_id") ?: continue
            val toId = transition.strVal("to_item_id") ?: continue
            val type = transition.strVal("type") ?: continue
            val spec = specFor(type) ?: continue
            val fromRef = itemById[fromId] ?: continue
            val toRef = itemById[toId] ?: continue
            if (fromRef.first != trackId || toRef.first != trackId) continue
            if (!trackById.containsKey(trackId)) continue
            if (tracksByType[trackId] !in spec.trackTypes) continue
            val from = fromRef.second
            val to = toRef.second
            if ((from.strVal("kind") ?: "clip") != "clip" || (to.strVal("kind") ?: "clip") != "clip") continue
            val fromStart = from.intVal("timeline_start_ms") ?: 0
            val fromEnd = fromStart + EditingDocuments.itemDurationMs(from)
            val toStart = to.intVal("timeline_start_ms") ?: 0
            val toEnd = toStart + EditingDocuments.itemDurationMs(to)
            if (fromEnd != toStart) continue
            val pair = fromId to toId
            if (!pairs.add(pair)) continue
            val currentDuration = transition.intVal("duration_ms") ?: continue
            val maxDuration = minOf(fromEnd - fromStart, toEnd - toStart)
            val targetDuration = minOf(currentDuration, maxDuration)
            if (targetDuration < spec.minDurationMs) continue
            if (targetDuration != currentDuration) {
                kept.add(transition.withInt("duration_ms", targetDuration))
            } else {
                kept.add(transition)
            }
        }
        return if (kept.size == raw.size && kept.indices.all { kept[it] === raw[it] }) {
            sequence
        } else {
            sequence.withKey("transitions", JsonArray(kept))
        }
    }

    fun catalogJson(): JsonObject = buildJsonObject {
        put(
            "types",
            buildJsonArray {
                for (spec in SPECS.values) {
                    add(
                        buildJsonObject {
                            put("type", spec.type)
                            put("label", spec.label)
                            put("description", spec.description)
                            put("track_types", JsonArray(spec.trackTypes.map { JsonPrimitive(it) }))
                            put("renderer_kind", spec.rendererKind)
                            put("default_duration_ms", spec.defaultDurationMs)
                            put("min_duration_ms", spec.minDurationMs)
                            put("max_duration_ms", spec.maxDurationMs)
                            put("default_alignment", spec.defaultAlignment)
                            put("alignments", JsonArray(spec.alignments.map { JsonPrimitive(it) }))
                            put(
                                "params",
                                buildJsonArray {
                                    add(
                                        buildJsonObject {
                                            put("name", "curve")
                                            put("label", "曲线")
                                            put("type", "enum")
                                            put("default", spec.defaultCurve)
                                            put(
                                                "options",
                                                buildJsonArray {
                                                    for ((value, text) in spec.curveOptions) {
                                                        add(
                                                            buildJsonObject {
                                                                put("value", value)
                                                                put("label", text)
                                                            },
                                                        )
                                                    }
                                                },
                                            )
                                        },
                                    )
                                },
                            )
                        },
                    )
                }
            },
        )
    }

    fun defaultParamsJson(type: String): JsonObject = normalizeParams(type, JsonObject(emptyMap()))
}
