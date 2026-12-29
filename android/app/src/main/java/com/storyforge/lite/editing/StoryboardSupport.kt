package com.storyforge.lite.editing

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put

/**
 * Pure (Android-free, unit-testable) helpers for EditingDocument 1.7 storyboards:
 * schema validation aligned with PC Pydantic models/validation.py, PC-aligned warnings,
 * manual beat/shot builders, and sequence landing reconciliation.
 * Unknown fields are preserved everywhere.
 */
object StoryboardSupport {
    val MODES = listOf("beats", "shots")
    val STATUSES = listOf("draft", "approved", "rejected", "archived")
    val SHOT_STATUSES = listOf("draft", "approved", "rejected")
    val NARRATIVE_ROLES = listOf("hook", "build", "turn", "payoff", "outro")
    val STORYBOARD_ID_PATTERN = Regex("^sbd_[a-f0-9]{12}$")
    val BEAT_ID_PATTERN = Regex("^bt_[a-f0-9]{12}$")
    val SHOT_ID_PATTERN = Regex("^sht_[a-f0-9]{12}$")

    data class AssetInfo(
        val type: String,
        val durationMs: Int?,
        val analysisStatus: String,
    )

    private fun fail(code: String, message: String): Nothing = throw EditingException(code, message)

    fun assetMap(doc: JsonObject): Map<String, AssetInfo> {
        val result = LinkedHashMap<String, AssetInfo>()
        (doc.objVal("assets")?.arrVal("items") ?: JsonArray(emptyList())).forEach { element ->
            val asset = element as? JsonObject ?: return@forEach
            val id = asset.strVal("id") ?: return@forEach
            val probe = asset.objVal("source")?.objVal("probe")
            val analysis = asset.objVal("analysis")
            result[id] = AssetInfo(
                type = asset.strVal("type") ?: "video",
                durationMs = analysis?.intVal("duration_ms") ?: probe?.intVal("duration_ms"),
                analysisStatus = analysis?.strVal("status") ?: "missing",
            )
        }
        return result
    }

    private fun isInt(element: JsonElement?): Boolean =
        (element as? JsonPrimitive)?.takeIf { !it.isString }?.content?.toIntOrNull() != null

    private fun isNumber(element: JsonElement?): Boolean =
        (element as? JsonPrimitive)?.takeIf { !it.isString }?.content?.toDoubleOrNull()?.isFinite() == true

    private fun stringArray(value: JsonElement?, path: String, issues: MutableList<String>): List<String> {
        if (value == null) return emptyList()
        val array = value as? JsonArray
        if (array == null) {
            issues.add("$path 必须是字符串数组")
            return emptyList()
        }
        val result = ArrayList<String>()
        for ((index, item) in array.withIndex()) {
            val text = (item as? JsonPrimitive)?.takeIf { it.isString }?.content
            if (text == null) {
                issues.add("$path[$index] 必须是字符串")
            } else {
                result.add(text)
            }
        }
        return result
    }

    private fun requireString(value: JsonElement?, path: String, issues: MutableList<String>, allowBlank: Boolean = false): String? {
        val text = (value as? JsonPrimitive)?.takeIf { it.isString }?.content
        if (text == null) {
            issues.add("$path 必须是字符串")
            return null
        }
        if (!allowBlank && text.isEmpty()) issues.add("$path 不能为空")
        return text
    }

    private fun checkRange(value: JsonElement?, path: String, issues: MutableList<String>, lowMustPositive: Boolean = false): Pair<Int, Int>? {
        if (value == null) return null
        val array = value as? JsonArray
        if (array == null || array.size != 2 || !isInt(array[0]) || !isInt(array[1])) {
            issues.add("$path 必须包含两个整数")
            return null
        }
        val low = (array[0] as JsonPrimitive).content.toInt()
        val high = (array[1] as JsonPrimitive).content.toInt()
        if (low < 0 || (lowMustPositive && low <= 0)) {
            issues.add("$path 起点非法：$low")
            return null
        }
        if (low > high) {
            issues.add("$path 起点不能大于终点：$low > $high")
            return null
        }
        return low to high
    }

    /** Validates all storyboards in [doc], including PC `register`-level unique ids. */
    fun validateStoryboards(doc: JsonObject): List<String> {
        val issues = ArrayList<String>()
        val boardsElement = doc["storyboards"]
        if (boardsElement == null || boardsElement is JsonNull) return issues
        if (boardsElement !is JsonArray) {
            issues.add("storyboards 必须是数组")
            return issues
        }
        val assets = assetMap(doc)
        val allIds = HashSet<String>()
        for ((index, element) in boardsElement.withIndex()) {
            val storyboard = element as? JsonObject
            if (storyboard == null) {
                issues.add("storyboards[$index] 含非对象项")
                continue
            }
            issues.addAll(validateOne(storyboard, assets, "storyboards[$index]", allIds))
        }
        return issues
    }

    fun validateOne(
        storyboard: JsonObject,
        assets: Map<String, AssetInfo>,
        path: String,
        allIds: MutableSet<String>? = null,
    ): List<String> {
        val issues = ArrayList<String>()
        val id = storyboard.strVal("id") ?: ""
        if (!STORYBOARD_ID_PATTERN.matches(id)) issues.add("故事板 id 非法：$path -> $id")
        if (allIds != null && !allIds.add(id) && id.isNotEmpty()) issues.add("故事板 ID 重复：$id")
        val name = requireString(storyboard["name"], "$path.name", issues)
        if (name != null && name.length > 120) issues.add("故事板 name 超过 120 个字符：$id")
        if (name != null && name.isEmpty()) issues.add("故事板 name 不能为空：$id")
        val revision = storyboard.intVal("revision")
        if (revision == null || revision < 1) issues.add("故事板 revision 必须 ≥ 1：$id")
        val statusElement = storyboard["status"]
        val status = when {
            statusElement == null -> "draft"
            statusElement !is JsonPrimitive || !statusElement.isString -> {
                issues.add("故事板 status 必须是字符串：$id"); "draft"
            }
            statusElement.content !in STATUSES -> {
                issues.add("故事板 status 非法：$id -> ${statusElement.content}"); "draft"
            }
            else -> statusElement.content
        }
        if (status == "approved") {
            val by = storyboard.strVal("approved_by")
            val at = storyboard.strVal("approved_at")
            if (by.isNullOrBlank() || at.isNullOrBlank()) {
                issues.add("已批准故事板缺少批准信息：$id")
            }
        }
        val modeElement = storyboard["mode"]
        val mode = when {
            modeElement == null -> "shots"
            modeElement !is JsonPrimitive || !modeElement.isString -> {
                issues.add("故事板 mode 必须是字符串：$id"); "shots"
            }
            modeElement.content !in MODES -> {
                issues.add("故事板 mode 非法：$id -> ${modeElement.content}"); "shots"
            }
            else -> modeElement.content
        }
        if (storyboard.containsKey("brief") && storyboard["brief"] !is JsonNull) {
            requireString(storyboard["brief"], "$path.brief", issues, allowBlank = true)
        }
        if (storyboard.containsKey("platform") && storyboard["platform"] !is JsonNull) {
            requireString(storyboard["platform"], "$path.platform", issues, allowBlank = true)
        }
        val targetDuration = storyboard.intVal("target_duration_ms")
        if (targetDuration == null || targetDuration < 0) {
            issues.add("故事板 target_duration_ms 必须 ≥ 0：$id")
        }
        val boardRange = checkRange(storyboard["duration_range_ms"], "$path.duration_range_ms", issues)
        if (storyboard.containsKey("constraints") && storyboard["constraints"] !is JsonNull && storyboard["constraints"] !is JsonObject) {
            issues.add("故事板 constraints 必须是对象：$id")
        }
        val beatsElement = storyboard["beats"]
        val shotsElement = storyboard["shots"]
        if (beatsElement != null && beatsElement !is JsonNull && beatsElement !is JsonArray) {
            issues.add("故事板 beats 必须是数组：$id")
        }
        if (shotsElement != null && shotsElement !is JsonNull && shotsElement !is JsonArray) {
            issues.add("故事板 shots 必须是数组：$id")
        }
        val beats = (beatsElement as? JsonArray)?.mapNotNull { it as? JsonObject } ?: emptyList()
        val shots = (shotsElement as? JsonArray)?.mapNotNull { it as? JsonObject } ?: emptyList()

        if (mode == "beats") {
            if (beats.isEmpty()) issues.add("beats 模式故事板缺少 beat：$id")
            if (shots.isNotEmpty()) issues.add("beats 模式故事板不能包含 shots：$id")
            if (boardRange == null) {
                issues.add("beats 模式故事板必须有有效的 duration_range_ms：$id")
            } else if (boardRange.first <= 0) {
                issues.add("beats 模式故事板必须有有效的 duration_range_ms：$id")
            }
            val orders = beats.mapNotNull { it.intVal("order") }
            if (orders.size != beats.size || orders.sorted() != (1..beats.size).toList()) {
                issues.add("beat order 必须从 1 连续排列：$id")
            }
            val beatIds = HashSet<String>()
            var totalMin = 0
            var totalMax = 0
            var rangeValid = true
            for ((index, beat) in beats.withIndex()) {
                val beatPath = "$path.beats[$index]"
                val beatId = beat.strVal("id") ?: ""
                if (!BEAT_ID_PATTERN.matches(beatId)) issues.add("beat id 非法：$beatPath -> $beatId")
                if (!beatIds.add(beatId) || (allIds != null && !allIds.add(beatId))) {
                    issues.add("beat id 重复：$beatId")
                }
                val order = beat.intVal("order")
                if (order == null || order < 1) issues.add("beat order 非法：$beatId")
                val purpose = requireString(beat["purpose"], "$beatPath.purpose", issues, allowBlank = true)
                if (purpose != null && purpose.isEmpty()) issues.add("beat purpose 不能为空：$beatId")
                val roleElement = beat["narrative_role"]
                if (roleElement != null && roleElement !is JsonNull) {
                    val role = (roleElement as? JsonPrimitive)?.takeIf { it.isString }?.content
                    if (role == null || role !in NARRATIVE_ROLES) issues.add("beat narrative_role 非法：$beatId")
                }
                val beatTarget = beat["duration_target_ms"]
                if (beatTarget != null) {
                    val value = beat.intVal("duration_target_ms")
                    if (value == null || value < 0) issues.add("beat duration_target_ms 必须 ≥ 0：$beatId")
                }
                val beatRange = checkRange(beat["duration_range_ms"], "$beatPath.duration_range_ms", issues, lowMustPositive = true)
                if (beatRange == null) {
                    rangeValid = false
                } else {
                    totalMin += beatRange.first
                    totalMax += beatRange.second
                }
                val preferred = stringArray(beat["preferred_asset_ids"], "$beatPath.preferred_asset_ids", issues)
                val locked = stringArray(beat["locked_asset_ids"], "$beatPath.locked_asset_ids", issues)
                for (assetId in preferred + locked) {
                    if (assetId !in assets) issues.add("beat 引用的素材不存在：$beatId -> $assetId")
                }
                stringArray(beat["must_include"], "$beatPath.must_include", issues)
                stringArray(beat["must_avoid"], "$beatPath.must_avoid", issues)
                val notes = beat["notes"]
                if (notes != null && notes !is JsonNull && notes !is JsonPrimitive) {
                    issues.add("beat notes 必须是字符串或 null：$beatId")
                }
            }
            if (boardRange != null && boardRange.first > 0 && rangeValid && beats.isNotEmpty()) {
                if (totalMin > boardRange.second || totalMax < boardRange.first) {
                    issues.add("各 beat 的时长范围总和与故事板总范围不相交：$id")
                }
            }
        } else {
            if (beats.isNotEmpty()) issues.add("shots 模式故事板不能包含 beats：$id")
            val orders = shots.mapNotNull { it.intVal("order") }
            if (orders.size != shots.size || orders.sorted() != (1..shots.size).toList()) {
                issues.add("镜头 order 必须从 1 连续排列：$id")
            }
            val shotIds = HashSet<String>()
            for ((index, shot) in shots.withIndex()) {
                val shotPath = "$path.shots[$index]"
                val shotId = shot.strVal("id") ?: ""
                if (!SHOT_ID_PATTERN.matches(shotId)) issues.add("镜头 id 非法：$shotPath -> $shotId")
                if (!shotIds.add(shotId) || (allIds != null && !allIds.add(shotId))) {
                    issues.add("镜头 ID 重复：$shotId")
                }
                val order = shot.intVal("order")
                if (order == null || order < 1) issues.add("镜头 order 非法：$shotId")
                if (shot["intent"] != null && shot["intent"] !is JsonNull) {
                    requireString(shot["intent"], "$shotPath.intent", issues, allowBlank = true)
                }
                val shotTarget = shot.intVal("duration_target_ms")
                if (shotTarget == null || shotTarget <= 0) issues.add("镜头 duration_target_ms 必须大于 0：$shotId")
                if (shot.containsKey("duration_range_ms")) {
                    checkRange(shot["duration_range_ms"], "$shotPath.duration_range_ms", issues)
                }
                stringArray(shot["must_include"], "$shotPath.must_include", issues)
                stringArray(shot["must_avoid"], "$shotPath.must_avoid", issues)
                val statusElementShot = shot["status"]
                if (statusElementShot != null && statusElementShot !is JsonNull) {
                    val shotStatus = (statusElementShot as? JsonPrimitive)?.takeIf { it.isString }?.content
                    if (shotStatus == null || shotStatus !in SHOT_STATUSES) issues.add("镜头 status 非法：$shotId")
                }
                val notes = shot["notes"]
                if (notes != null && notes !is JsonNull && notes !is JsonPrimitive) {
                    issues.add("镜头 notes 必须是字符串或 null：$shotId")
                }
                if (shot.strVal("created_at").isNullOrBlank()) issues.add("镜头缺少 created_at：$shotId")
                if (shot.strVal("updated_at").isNullOrBlank()) issues.add("镜头缺少 updated_at：$shotId")
                val candidates = shot["candidate_refs"]
                if (candidates != null && candidates !is JsonNull) {
                    val array = candidates as? JsonArray
                    if (array == null) {
                        issues.add("镜头 candidate_refs 必须是数组：$shotId")
                    } else {
                        for ((ci, candidateElement) in array.withIndex()) {
                            val candidate = candidateElement as? JsonObject
                            if (candidate == null) {
                                issues.add("镜头 candidate_refs[$ci] 必须是对象：$shotId")
                                continue
                            }
                            val assetId = candidate.strVal("asset_id") ?: ""
                            val asset = assets[assetId]
                            if (asset == null) {
                                issues.add("镜头候选素材不存在：$shotId -> $assetId")
                                continue
                            }
                            val inMs = candidate.intVal("in_ms") ?: -1
                            val outMs = candidate.intVal("out_ms") ?: -1
                            if (inMs < 0 || outMs <= inMs) issues.add("镜头候选区间非法：$shotId")
                            if (asset.durationMs != null && outMs > asset.durationMs) {
                                issues.add("镜头候选区间超出素材时长：$shotId")
                            }
                            if (candidate.containsKey("score") && candidate["score"] !is JsonNull && !isNumber(candidate["score"])) {
                                issues.add("镜头候选 score 必须是数字：$shotId")
                            }
                            if (candidate.containsKey("reason") && candidate["reason"] !is JsonNull) {
                                requireString(candidate["reason"], "$shotPath.candidate_refs[$ci].reason", issues, allowBlank = true)
                            }
                        }
                    }
                }
            }
        }
        return issues
    }

    fun validateSequenceRef(sequence: JsonObject, doc: JsonObject): List<String> {
        val issues = ArrayList<String>()
        val refElement = sequence["storyboard_ref"]
        if (refElement == null || refElement is JsonNull) return issues
        val ref = refElement as? JsonObject
        if (ref == null) {
            issues.add("sequence.storyboard_ref 必须是对象或 null")
            return issues
        }
        val id = ref.strVal("id") ?: ""
        if (!STORYBOARD_ID_PATTERN.matches(id)) issues.add("storyboard_ref id 非法：$id")
        val revision = ref.intVal("revision")
        if (revision == null || revision < 1) issues.add("storyboard_ref revision 必须 ≥ 1")
        val storyboard = (doc.arrVal("storyboards") ?: JsonArray(emptyList()))
            .mapNotNull { it as? JsonObject }.firstOrNull { it.strVal("id") == id }
        if (storyboard == null) {
            issues.add("序列绑定的故事板不存在：$id")
        } else if (revision != null && revision > (storyboard.intVal("revision") ?: 1)) {
            issues.add("序列绑定的故事板 revision 不存在：$id")
        }
        return issues
    }

    fun issuesFor(doc: JsonObject, storyboard: JsonObject): List<String> =
        validateOne(storyboard, assetMap(doc), "storyboard")

    /** PC-aligned storyboard warnings (validate_storyboard / _collect_warnings). */
    fun warningsFor(doc: JsonObject, storyboard: JsonObject): List<String> {
        val warnings = ArrayList<String>()
        val assets = assetMap(doc)
        val name = storyboard.strVal("name") ?: "故事板"
        val range = storyboard.arrVal("duration_range_ms")
        val low = (range?.getOrNull(0) as? JsonPrimitive)?.content?.toIntOrNull() ?: 0
        val high = (range?.getOrNull(1) as? JsonPrimitive)?.content?.toIntOrNull() ?: 0
        val hasRange = range != null && range.size == 2
        val status = storyboard.strVal("status") ?: "draft"
        val mode = storyboard.strVal("mode") ?: "shots"
        if (mode == "beats") {
            val beats = storyboard.arrVal("beats")?.mapNotNull { it as? JsonObject } ?: emptyList()
            if (beats.size > 12) {
                warnings.add("故事板「$name」有 ${beats.size} 个 beat，建议控制在 3–8 个")
            }
            val totalTarget = beats.sumOf { it.intVal("duration_target_ms") ?: 0 }
            if (hasRange && (totalTarget < low || totalTarget > high)) {
                warnings.add("故事板「$name」beat 目标时长合计 ${totalTarget}ms 超出范围")
            }
            for (beat in beats) {
                val beatTarget = beat.intVal("duration_target_ms") ?: 0
                val beatRange = beat.arrVal("duration_range_ms")
                if (beatTarget > 0 && beatRange != null && beatRange.size == 2) {
                    val bLow = (beatRange[0] as? JsonPrimitive)?.content?.toIntOrNull() ?: 0
                    val bHigh = (beatRange[1] as? JsonPrimitive)?.content?.toIntOrNull() ?: 0
                    if (beatTarget < bLow || beatTarget > bHigh) {
                        warnings.add("beat「${beat.strVal("purpose") ?: beat.strVal("id") ?: ""}」目标时长不在范围内")
                    }
                }
                val refIds = (beat.arrVal("preferred_asset_ids")?.mapNotNull { (it as? JsonPrimitive)?.takeIf { p -> p.isString }?.content } ?: emptyList()) +
                    (beat.arrVal("locked_asset_ids")?.mapNotNull { (it as? JsonPrimitive)?.takeIf { p -> p.isString }?.content } ?: emptyList())
                for (assetId in refIds) {
                    val asset = assets[assetId] ?: continue
                    if (asset.type == "video" && asset.analysisStatus != "ready") {
                        warnings.add("beat「${beat.strVal("purpose") ?: beat.strVal("id") ?: ""}」引用了尚未分析完成的视频素材「${assetName(doc, assetId)}」")
                    }
                }
            }
            return warnings
        }
        val shots = storyboard.arrVal("shots")?.mapNotNull { it as? JsonObject } ?: emptyList()
        val totalTarget = shots.sumOf { it.intVal("duration_target_ms") ?: 0 }
        if (hasRange && (totalTarget < low || totalTarget > high)) {
            warnings.add("故事板「$name」总目标时长 ${totalTarget}ms 超出范围")
        }
        for (shot in shots) {
            val shotId = shot.strVal("id") ?: ""
            val target = shot.intVal("duration_target_ms") ?: 0
            val refs = shot.arrVal("candidate_refs")?.mapNotNull { it as? JsonObject } ?: emptyList()
            if (refs.isEmpty()) warnings.add("镜头「${shot.strVal("intent")?.takeIf { it.isNotBlank() } ?: shotId}」还没有候选区间")
            for (candidate in refs) {
                val inMs = candidate.intVal("in_ms") ?: 0
                val outMs = candidate.intVal("out_ms") ?: 0
                if (target > 0) {
                    val deviation = kotlin.math.abs((outMs - inMs) - target)
                    if (deviation.toDouble() / target > 0.2) {
                        warnings.add("镜头候选区间与目标时长偏差超过 20%：$shotId")
                    }
                }
            }
            if (status == "approved" && (shot.strVal("status") ?: "draft") == "draft") {
                warnings.add("已批准故事板仍有草稿镜头：$shotId")
            }
        }
        return warnings
    }

    private fun assetName(doc: JsonObject, assetId: String): String =
        (doc.objVal("assets")?.arrVal("items") ?: JsonArray(emptyList()))
            .mapNotNull { it as? JsonObject }
            .firstOrNull { it.strVal("id") == assetId }
            ?.strVal("name") ?: assetId

    fun landing(sequence: JsonObject?, storyboard: JsonObject): JsonObject = buildJsonObject {
        val seq = sequence ?: buildJsonObject { }
        val tracks = seq.arrVal("tracks")?.mapNotNull { it as? JsonObject } ?: emptyList()
        val mode = storyboard.strVal("mode") ?: "shots"
        put("storyboard_id", storyboard.strVal("id") ?: "")
        put("storyboard_revision", storyboard.intVal("revision") ?: 1)
        put("sequence_id", seq.strVal("id") ?: "")
        put("mode", mode)
        val shotEntries = ArrayList<JsonObject>()
        val beatEntries = ArrayList<JsonObject>()
        val orphanIds = ArrayList<String>()
        if (mode == "beats") {
            val bound = LinkedHashMap<String, MutableList<JsonObject>>()
            for (track in tracks) {
                for (item in track.arrVal("items")?.mapNotNull { it as? JsonObject } ?: emptyList()) {
                    val beatId = item.strVal("beat_id") ?: continue
                    bound.getOrPut(beatId) { ArrayList() }.add(item)
                }
            }
            val videoItemIds = tracks.filter { it.strVal("type") == "video" }
                .flatMap { it.arrVal("items")?.mapNotNull { e -> e as? JsonObject } ?: emptyList() }
                .mapNotNull { it.strVal("id") }.toSet()
            val beatIds = HashSet<String>()
            val beats = (storyboard.arrVal("beats") ?: JsonArray(emptyList()))
                .mapNotNull { it as? JsonObject }
                .sortedBy { it.intVal("order") ?: 0 }
            for (beat in beats) {
                val beatId = beat.strVal("id") ?: ""
                beatIds.add(beatId)
                val items = bound[beatId] ?: emptyList()
                val actualItems = items.filter { it.strVal("kind") == "clip" && (it.strVal("id") ?: "") in videoItemIds }
                val actual = actualItems.sumOf { EditingDocuments.itemDurationMs(it) }
                val range = beat.arrVal("duration_range_ms")
                val low = (range?.getOrNull(0) as? JsonPrimitive)?.content?.toIntOrNull() ?: 0
                val high = (range?.getOrNull(1) as? JsonPrimitive)?.content?.toIntOrNull() ?: 0
                val status = when {
                    items.isEmpty() -> "missing"
                    range != null && range.size == 2 && high > 0 && (actual < low || actual > high) -> "deviation"
                    else -> "landed"
                }
                beatEntries.add(buildJsonObject {
                    put("beat_id", beatId)
                    put("order", beat.intVal("order") ?: 0)
                    put("status", status)
                    put("item_ids", JsonArray(items.map { JsonPrimitive(it.strVal("id") ?: "") }))
                    put("actual_duration_ms", actual)
                    put("target_duration_ms", beat.intVal("duration_target_ms") ?: 0)
                    put("range_ms", JsonArray(listOf(JsonPrimitive(low), JsonPrimitive(high))))
                    put("deviation_ms", actual - (beat.intVal("duration_target_ms") ?: 0))
                    put("missing", items.isEmpty())
                })
            }
            for (track in tracks.filter { it.strVal("type") == "video" }) {
                for (item in track.arrVal("items")?.mapNotNull { it as? JsonObject } ?: emptyList()) {
                    val beatId = item.strVal("beat_id") ?: continue
                    if (beatId !in beatIds) orphanIds.add(item.strVal("id") ?: "")
                }
            }
        } else {
            val bound = LinkedHashMap<String, MutableList<JsonObject>>()
            for (track in tracks.filter { it.strVal("type") == "video" }) {
                for (item in track.arrVal("items")?.mapNotNull { it as? JsonObject } ?: emptyList()) {
                    if (item.strVal("kind") != "clip") continue
                    val shotId = item.strVal("shot_id") ?: continue
                    bound.getOrPut(shotId) { ArrayList() }.add(item)
                }
            }
            val shotIds = HashSet<String>()
            val shots = (storyboard.arrVal("shots") ?: JsonArray(emptyList()))
                .mapNotNull { it as? JsonObject }
                .sortedBy { it.intVal("order") ?: 0 }
            for (shot in shots) {
                val shotId = shot.strVal("id") ?: ""
                shotIds.add(shotId)
                val items = bound[shotId] ?: emptyList()
                val actual = items.sumOf { EditingDocuments.itemDurationMs(it) }
                val range = shot.arrVal("duration_range_ms")
                val low = (range?.getOrNull(0) as? JsonPrimitive)?.content?.toIntOrNull() ?: 0
                val high = (range?.getOrNull(1) as? JsonPrimitive)?.content?.toIntOrNull() ?: 0
                val status = when {
                    items.isEmpty() -> "missing"
                    range != null && range.size == 2 && high > 0 && (actual < low || actual > high) -> "deviation"
                    else -> "landed"
                }
                shotEntries.add(buildJsonObject {
                    put("shot_id", shotId)
                    put("order", shot.intVal("order") ?: 0)
                    put("status", status)
                    put("item_ids", JsonArray(items.map { JsonPrimitive(it.strVal("id") ?: "") }))
                    put("actual_duration_ms", actual)
                    put("target_duration_ms", shot.intVal("duration_target_ms") ?: 0)
                    put("deviation_ms", actual - (shot.intVal("duration_target_ms") ?: 0))
                    put("missing", items.isEmpty())
                })
            }
            for (track in tracks.filter { it.strVal("type") == "video" }) {
                for (item in track.arrVal("items")?.mapNotNull { it as? JsonObject } ?: emptyList()) {
                    if (item.strVal("kind") != "clip") continue
                    val shotId = item.strVal("shot_id") ?: continue
                    if (shotId !in shotIds) orphanIds.add(item.strVal("id") ?: "")
                }
            }
        }
        put("shots", JsonArray(shotEntries))
        put("beats", JsonArray(beatEntries))
        put("orphan_item_ids", JsonArray(orphanIds.map { JsonPrimitive(it) }))
    }

    /** Raw storyboard object + computed issues/warnings/landing, unknown fields preserved. */
    fun detailView(doc: JsonObject, sequence: JsonObject?, storyboard: JsonObject): JsonObject = buildJsonObject {
        for ((key, value) in storyboard) put(key, value)
        if (storyboard["mode"] == null) put("mode", "shots")
        if (storyboard["status"] == null) put("status", "draft")
        if (storyboard["brief"] == null) put("brief", "")
        if (storyboard["platform"] == null) put("platform", "")
        if (storyboard["duration_range_ms"] == null) {
            put("duration_range_ms", buildJsonArray { add(JsonPrimitive(0)); add(JsonPrimitive(0)) })
        }
        if (storyboard["target_duration_ms"] == null) put("target_duration_ms", 0)
        if (storyboard["constraints"] == null) put("constraints", buildJsonObject { })
        if (storyboard["beats"] == null) put("beats", JsonArray(emptyList()))
        if (storyboard["shots"] == null) put("shots", JsonArray(emptyList()))
        put("issues", JsonArray(issuesFor(doc, storyboard).map { JsonPrimitive(it) }))
        put("warnings", JsonArray(warningsFor(doc, storyboard).map { JsonPrimitive(it) }))
        put("landing", landing(sequence, storyboard))
    }

    fun catalogJson(): JsonObject = buildJsonObject {
        put("modes", JsonArray(MODES.map { buildJsonObject { put("value", it); put("label", if (it == "beats") "段落" else "镜头") } }))
        put("statuses", JsonArray(STATUSES.map { JsonPrimitive(it) }))
        put("shot_statuses", JsonArray(SHOT_STATUSES.map { JsonPrimitive(it) }))
        put("narrative_roles", JsonArray(NARRATIVE_ROLES.map { JsonPrimitive(it) }))
    }

    // --- manual builders (strict input typing; preserve unknown fields) ------------------------

    private fun optString(raw: JsonObject, key: String, path: String): String? {
        if (!raw.containsKey(key)) return null
        val element = raw[key]
        if (element is JsonNull) return null
        return (element as? JsonPrimitive)?.takeIf { it.isString }?.content
            ?: fail("EDITING_OP_INVALID", "$path.$key 必须是字符串")
    }

    private fun reqString(raw: JsonObject, key: String, path: String): String {
        return optString(raw, key, path) ?: if (raw.containsKey(key) && raw[key] is JsonNull) {
            fail("EDITING_OP_INVALID", "$path.$key 不能为 null")
        } else fail("EDITING_OP_INVALID", "缺少 $path.$key")
    }

    private fun optInt(raw: JsonObject, key: String, path: String): Int? {
        if (!raw.containsKey(key)) return null
        val element = raw[key]
        if (element is JsonNull) return null
        val value = (element as? JsonPrimitive)?.takeIf { !it.isString }?.content?.toIntOrNull()
        return value ?: fail("EDITING_OP_INVALID", "$path.$key 必须是整数")
    }

    private fun reqInt(raw: JsonObject, key: String, path: String): Int =
        optInt(raw, key, path) ?: fail("EDITING_OP_INVALID", "缺少 $path.$key")

    private fun optArray(raw: JsonObject, key: String, path: String): JsonArray? {
        if (!raw.containsKey(key)) return null
        val element = raw[key]
        if (element is JsonNull) return null
        return element as? JsonArray ?: fail("EDITING_OP_INVALID", "$path.$key 必须是数组")
    }

    private fun optObject(raw: JsonObject, key: String, path: String): JsonObject? {
        if (!raw.containsKey(key)) return null
        val element = raw[key]
        if (element is JsonNull) return null
        return element as? JsonObject ?: fail("EDITING_OP_INVALID", "$path.$key 必须是对象")
    }

    private fun stringListFrom(raw: JsonObject, key: String, path: String): List<String> {
        val array = optArray(raw, key, path) ?: return emptyList()
        val result = ArrayList<String>()
        for ((index, element) in array.withIndex()) {
            val text = (element as? JsonPrimitive)?.takeIf { it.isString }?.content
                ?: fail("EDITING_OP_INVALID", "$path.$key[$index] 必须是字符串")
            result.add(text)
        }
        return result
    }

    private fun intPairFrom(raw: JsonObject, key: String, path: String, default: Pair<Int, Int>): JsonArray {
        val array = optArray(raw, key, path) ?: return buildJsonArray {
            add(JsonPrimitive(default.first)); add(JsonPrimitive(default.second))
        }
        if (array.size != 2) fail("EDITING_OP_INVALID", "$path.$key 必须包含两个整数")
        val low = (array[0] as? JsonPrimitive)?.takeIf { !it.isString }?.content?.toIntOrNull()
            ?: fail("EDITING_OP_INVALID", "$path.$key[0] 必须是整数")
        val high = (array[1] as? JsonPrimitive)?.takeIf { !it.isString }?.content?.toIntOrNull()
            ?: fail("EDITING_OP_INVALID", "$path.$key[1] 必须是整数")
        if (low < 0 || low > high) fail("EDITING_VALIDATION_FAILED", "$path.$key 非法：[$low, $high]")
        return buildJsonArray { add(JsonPrimitive(low)); add(JsonPrimitive(high)) }
    }

    private fun stringArrayJson(values: List<String>): JsonArray = JsonArray(values.map { JsonPrimitive(it) })

    private fun unknownFields(raw: JsonObject, known: Set<String>): Map<String, JsonElement> =
        raw.filterKeys { it !in known }

    fun buildBeat(raw: JsonObject, fallbackOrder: Int, nowIso: String, existing: JsonObject? = null, allExistingIds: Set<String> = emptySet()): JsonObject {
        val path = "beat"
        val rawId = optString(raw, "id", path)
        val id = when {
            rawId == null -> EditingIds.beat()
            !BEAT_ID_PATTERN.matches(rawId) -> fail("EDITING_VALIDATION_FAILED", "beat id 非法：$rawId")
            rawId in allExistingIds && existing?.strVal("id") != rawId -> fail("EDITING_VALIDATION_FAILED", "beat id 重复：$rawId")
            else -> rawId
        }
        val order = optInt(raw, "order", path) ?: fallbackOrder
        if (order < 1) fail("EDITING_VALIDATION_FAILED", "beat order 必须 ≥ 1")
        val purpose = reqString(raw, "purpose", path)
        if (purpose.isEmpty()) fail("EDITING_VALIDATION_FAILED", "beat purpose 不能为空")
        val role = optString(raw, "narrative_role", path)
        if (role != null && role !in NARRATIVE_ROLES) fail("EDITING_VALIDATION_FAILED", "beat narrative_role 非法：$role")
        val target = optInt(raw, "duration_target_ms", path) ?: 0
        if (target < 0) fail("EDITING_VALIDATION_FAILED", "beat duration_target_ms 必须 ≥ 0")
        val range = intPairFrom(raw, "duration_range_ms", path, 0 to 0)
        val low = (range[0] as JsonPrimitive).content.toInt()
        if (low <= 0) fail("EDITING_VALIDATION_FAILED", "beat duration_range_ms 起点必须大于 0")
        val preferred = stringListFrom(raw, "preferred_asset_ids", path)
        val locked = stringListFrom(raw, "locked_asset_ids", path)
        val mustInclude = stringListFrom(raw, "must_include", path)
        val mustAvoid = stringListFrom(raw, "must_avoid", path)
        val notes = if (raw.containsKey("notes")) optString(raw, "notes", path) else null
        val base = existing ?: JsonObject(emptyMap())
        val known = setOf("id", "order", "purpose", "narrative_role", "duration_target_ms", "duration_range_ms", "preferred_asset_ids", "locked_asset_ids", "must_include", "must_avoid", "notes")
        return buildJsonObject {
            for ((key, value) in base) put(key, value)
            for ((key, value) in unknownFields(raw, known)) put(key, value)
            put("id", id)
            put("order", order)
            put("purpose", purpose)
            if (role != null) put("narrative_role", role) else put("narrative_role", JsonNull)
            put("duration_target_ms", target)
            put("duration_range_ms", range)
            put("preferred_asset_ids", stringArrayJson(preferred))
            put("locked_asset_ids", stringArrayJson(locked))
            put("must_include", stringArrayJson(mustInclude))
            put("must_avoid", stringArrayJson(mustAvoid))
            if (notes != null) put("notes", notes) else put("notes", JsonNull)
        }
    }

    fun replaceBeats(existing: List<JsonObject>, specs: JsonArray, nowIso: String): JsonArray {
        val existingById = existing.associateBy { it.strVal("id") ?: "" }
        val used = HashSet<String>()
        val result = ArrayList<JsonObject>()
        for ((index, element) in specs.withIndex()) {
            val raw = element as? JsonObject ?: fail("EDITING_OP_INVALID", "beats[$index] 必须是对象")
            val rawId = optString(raw, "id", "beats[$index]")
            val existingBeat = rawId?.let { existingById[it] }
            val beat = buildBeat(raw, index + 1, nowIso, existingBeat, used)
            val id = beat.strVal("id") ?: ""
            if (!used.add(id)) fail("EDITING_VALIDATION_FAILED", "beat id 重复：$id")
            result.add(beat)
        }
        return JsonArray(result.sortedBy { it.intVal("order") ?: 0 })
    }

    private fun candidateRefsFrom(raw: JsonObject, path: String): List<JsonObject> {
        val array = optArray(raw, "candidate_refs", path) ?: return emptyList()
        val result = ArrayList<JsonObject>()
        for ((index, element) in array.withIndex()) {
            val candidate = element as? JsonObject
                ?: fail("EDITING_OP_INVALID", "$path.candidate_refs[$index] 必须是对象")
            val known = setOf("asset_id", "in_ms", "out_ms", "score", "reason")
            val assetId = reqString(candidate, "asset_id", "$path.candidate_refs[$index]")
            val inMs = reqInt(candidate, "in_ms", "$path.candidate_refs[$index]")
            val outMs = reqInt(candidate, "out_ms", "$path.candidate_refs[$index]")
            if (inMs < 0 || outMs <= inMs) fail("EDITING_VALIDATION_FAILED", "镜头候选区间非法")
            val scoreElement = candidate["score"]
            if (scoreElement != null && scoreElement !is JsonNull && !isNumber(scoreElement)) {
                fail("EDITING_OP_INVALID", "$path.candidate_refs[$index].score 必须是数字")
            }
            val reason = optString(candidate, "reason", "$path.candidate_refs[$index]")
            result.add(buildJsonObject {
                for ((key, value) in unknownFields(candidate, known)) put(key, value)
                put("asset_id", assetId)
                put("in_ms", inMs)
                put("out_ms", outMs)
                if (scoreElement != null && scoreElement !is JsonNull) put("score", scoreElement)
                if (reason != null) put("reason", reason)
            })
        }
        return result
    }

    fun buildShot(raw: JsonObject, order: Int, nowIso: String, existing: JsonObject? = null, updating: Boolean = false): JsonObject {
        val path = "shot"
        val known = setOf("id", "order", "intent", "duration_target_ms", "duration_range_ms", "must_include", "must_avoid", "candidate_refs", "status", "notes", "created_at", "updated_at")
        val base = existing ?: JsonObject(emptyMap())
        val id = existing?.strVal("id") ?: EditingIds.shot()
        val intent = if (updating && !raw.containsKey("intent")) base.strVal("intent") ?: "" else optString(raw, "intent", path) ?: ""
        val target: Int = if (updating && !raw.containsKey("duration_target_ms")) {
            base.intVal("duration_target_ms") ?: 0
        } else {
            reqInt(raw, "duration_target_ms", path)
        }
        if (target <= 0) fail("EDITING_VALIDATION_FAILED", "镜头 duration_target_ms 必须大于 0")
        val range: JsonArray = if (updating && !raw.containsKey("duration_range_ms")) {
            base["duration_range_ms"] as? JsonArray
                ?: buildJsonArray { add(JsonPrimitive(0)); add(JsonPrimitive(0)) }
        } else {
            intPairFrom(raw, "duration_range_ms", path, 0 to 0)
        }
        if (updating && !raw.containsKey("duration_range_ms")) {
            val low = (range.getOrNull(0) as? JsonPrimitive)?.content?.toIntOrNull() ?: 0
            val high = (range.getOrNull(1) as? JsonPrimitive)?.content?.toIntOrNull() ?: 0
            if (range.size != 2 || low > high) fail("EDITING_VALIDATION_FAILED", "镜头 duration_range_ms 非法")
        }
        val mustInclude = if (updating && !raw.containsKey("must_include")) {
            base.arrVal("must_include")?.mapNotNull { (it as? JsonPrimitive)?.takeIf { p -> p.isString }?.content } ?: emptyList()
        } else stringListFrom(raw, "must_include", path)
        val mustAvoid = if (updating && !raw.containsKey("must_avoid")) {
            base.arrVal("must_avoid")?.mapNotNull { (it as? JsonPrimitive)?.takeIf { p -> p.isString }?.content } ?: emptyList()
        } else stringListFrom(raw, "must_avoid", path)
        val candidateRefs = if (updating && !raw.containsKey("candidate_refs")) {
            base.arrVal("candidate_refs")?.mapNotNull { it as? JsonObject } ?: emptyList()
        } else candidateRefsFrom(raw, path)
        val status = if (updating && !raw.containsKey("status")) {
            base.strVal("status") ?: "draft"
        } else optString(raw, "status", path) ?: "draft"
        if (status !in SHOT_STATUSES) fail("EDITING_VALIDATION_FAILED", "镜头 status 非法：$status")
        val notes = if (updating && !raw.containsKey("notes")) {
            base.strVal("notes")
        } else if (raw.containsKey("notes")) optString(raw, "notes", path) else null
        val createdAt = existing?.strVal("created_at") ?: nowIso
        return buildJsonObject {
            for ((key, value) in base) put(key, value)
            for ((key, value) in unknownFields(raw, known)) put(key, value)
            put("id", id)
            put("order", existing?.intVal("order") ?: order)
            put("intent", intent)
            put("duration_target_ms", target)
            put("duration_range_ms", range)
            put("must_include", stringArrayJson(mustInclude))
            put("must_avoid", stringArrayJson(mustAvoid))
            put("candidate_refs", JsonArray(candidateRefs))
            put("status", status)
            if (notes != null) put("notes", notes) else put("notes", JsonNull)
            put("created_at", createdAt)
            put("updated_at", nowIso)
        }
    }

    fun buildStoryboard(payload: JsonObject, nowIso: String, id: String): JsonObject {
        val path = "storyboard"
        val known = setOf("id", "name", "revision", "status", "mode", "brief", "platform", "target_duration_ms", "duration_range_ms", "constraints", "beats", "shots", "approved_by", "approved_at", "created_at", "updated_at")
        val name = reqString(payload, "name", path)
        if (name.isEmpty() || name.length > 120) fail("EDITING_VALIDATION_FAILED", "故事板 name 必须为 1–120 个字符")
        val mode = optString(payload, "mode", path) ?: "shots"
        if (mode !in MODES) fail("EDITING_VALIDATION_FAILED", "故事板 mode 非法：$mode")
        val brief = optString(payload, "brief", path) ?: ""
        val platform = optString(payload, "platform", path) ?: ""
        val target = optInt(payload, "target_duration_ms", path) ?: 0
        if (target < 0) fail("EDITING_VALIDATION_FAILED", "故事板 target_duration_ms 必须 ≥ 0")
        val range = intPairFrom(payload, "duration_range_ms", path, 0 to 0)
        val constraints = optObject(payload, "constraints", path) ?: buildJsonObject { }
        val beatsArray = optArray(payload, "beats", path)
        val beats = if (beatsArray == null) JsonArray(emptyList()) else replaceBeats(emptyList(), beatsArray, nowIso)
        return buildJsonObject {
            for ((key, value) in unknownFields(payload, known)) put(key, value)
            put("id", id)
            put("name", name)
            put("revision", 1)
            put("status", "draft")
            put("mode", mode)
            put("brief", brief)
            put("platform", platform)
            put("target_duration_ms", target)
            put("duration_range_ms", range)
            put("constraints", constraints)
            put("beats", beats)
            put("shots", JsonArray(emptyList()))
            put("approved_by", JsonNull)
            put("approved_at", JsonNull)
            put("created_at", nowIso)
            put("updated_at", nowIso)
        }
    }

    fun applyStoryboardUpdate(existing: JsonObject, payload: JsonObject, nowIso: String): JsonObject {
        val path = "storyboard"
        var next = existing
        optString(payload, "name", path)?.let { name ->
            if (name.isEmpty() || name.length > 120) fail("EDITING_VALIDATION_FAILED", "故事板 name 必须为 1–120 个字符")
            next = next.withText("name", name)
        }
        if (payload.containsKey("brief")) {
            val brief = optString(payload, "brief", path) ?: fail("EDITING_OP_INVALID", "brief 不能为 null")
            next = next.withText("brief", brief)
        }
        if (payload.containsKey("platform")) {
            val platform = optString(payload, "platform", path) ?: fail("EDITING_OP_INVALID", "platform 不能为 null")
            next = next.withText("platform", platform)
        }
        if (payload.containsKey("mode")) {
            val mode = optString(payload, "mode", path) ?: fail("EDITING_OP_INVALID", "mode 不能为 null")
            if (mode !in MODES) fail("EDITING_VALIDATION_FAILED", "故事板 mode 非法：$mode")
            next = next.withText("mode", mode)
        }
        if (payload.containsKey("target_duration_ms")) {
            val target = optInt(payload, "target_duration_ms", path)
                ?: fail("EDITING_OP_INVALID", "target_duration_ms 必须是整数")
            if (target < 0) fail("EDITING_VALIDATION_FAILED", "故事板 target_duration_ms 必须 ≥ 0")
            next = next.withInt("target_duration_ms", target)
        }
        if (payload.containsKey("duration_range_ms")) {
            val range = intPairFrom(payload, "duration_range_ms", path, 0 to 0)
            next = next.withKey("duration_range_ms", range)
        }
        if (payload.containsKey("constraints")) {
            val constraints = optObject(payload, "constraints", path)
                ?: fail("EDITING_OP_INVALID", "constraints 必须是对象")
            next = next.withKey("constraints", constraints)
        }
        if (payload.containsKey("beats")) {
            val specs = optArray(payload, "beats", path)
                ?: fail("EDITING_OP_INVALID", "beats 必须是数组")
            val existingBeats = next.arrVal("beats")?.mapNotNull { it as? JsonObject } ?: emptyList()
            next = next.withKey("beats", replaceBeats(existingBeats, specs, nowIso))
        }
        next = next.withKeys(
            mapOf(
                "revision" to JsonPrimitive((existing.intVal("revision") ?: 1) + 1),
                "updated_at" to JsonPrimitive(nowIso),
            ),
        )
        return next
    }
}
