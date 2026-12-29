package com.storyforge.lite.editing

import com.storyforge.lite.analysis.AnalysisJson
import com.storyforge.lite.core.TimeUtil
import com.storyforge.lite.data.ProjectRecord
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import java.security.SecureRandom
import kotlin.math.ceil
import kotlin.math.max
import kotlin.math.roundToInt

// --- small JSON helpers shared by the editing and agent packages ----------------

internal fun JsonElement?.strValOrNull(): String? = (this as? JsonPrimitive)?.takeIf { it.isString }?.content
internal fun JsonObject.strVal(key: String): String? = this[key].strValOrNull()
internal fun JsonObject.intVal(key: String): Int? =
    (this[key] as? JsonPrimitive)?.takeIf { !it.isString }?.content?.toIntOrNull()
internal fun JsonObject.doubleVal(key: String): Double? =
    (this[key] as? JsonPrimitive)?.takeIf { !it.isString }?.content?.toDoubleOrNull()
internal fun JsonObject.boolVal(key: String): Boolean? =
    (this[key] as? JsonPrimitive)?.takeIf { !it.isString }?.content?.toBooleanStrictOrNull()
internal fun JsonObject.objVal(key: String): JsonObject? = this[key] as? JsonObject
internal fun JsonObject.arrVal(key: String): JsonArray? = this[key] as? JsonArray
internal fun JsonObject.withKey(key: String, value: JsonElement): JsonObject = JsonObject(this + (key to value))
internal fun JsonObject.withKeys(values: Map<String, JsonElement>): JsonObject = JsonObject(this + values)
internal fun JsonObject.withInt(key: String, value: Int): JsonObject = withKey(key, JsonPrimitive(value))
internal fun JsonObject.withText(key: String, value: String): JsonObject = withKey(key, JsonPrimitive(value))

object EditingIds {
    private val random = SecureRandom()

    private fun hex12(): String {
        val buffer = ByteArray(6)
        random.nextBytes(buffer)
        return buffer.joinToString("") { (it.toInt() and 0xff).toString(16).padStart(2, '0') }
    }

    fun random(prefix: String): String = prefix + hex12()
    fun asset(): String = random("ast_")
    fun sequence(): String = random("seq_")
    fun track(): String = random("trk_")
    fun item(): String = random("itm_")
    fun storyboard(): String = random("sbd_")
    fun effect(): String = random("fx_")
    fun beat(): String = random("bt_")
    fun style(): String = random("sty_")
    fun draft(): String = random("drf_")
    fun session(): String = random("dsn_")
    fun message(): String = random("dms_")
    fun turn(): String = random("turn_")
    fun artifact(): String = random("art_")
    fun transaction(): String = random("txn_")
    fun shotList(): String = random("shl_")
    fun transition(): String = random("trn_")
    fun marker(): String = random("mkr_")
    fun font(): String = random("fnt_")
    fun shot(): String = random("sht_")
    fun linkedGroup(): String = random("lnk_")
}

/** Snapshot of one project media file with its latest analysis state. */
data class AssetSyncInfo(
    val mediaId: String,
    val fileName: String,
    val fileType: String,
    val fileSize: Long,
    val relativePath: String,
    val sha256: String?,
    val durationMs: Int?,
    val analysisStatus: String,
    val analysisRunId: String?,
)

/**
 * Pure (Android-free, unit-testable) builders for the PC-compatible EditingDocument schema 1.7.
 * The Android lite editor only fills the subset it uses: meta, settings, assets, one main sequence
 * with video/audio/subtitle tracks, clip/text items and storyboards; the remaining collections are
 * kept as empty arrays so a PC-side Pydantic validation still passes.
 */
object EditingDocuments {
    const val SCHEMA_VERSION = "1.7"
    const val DOCUMENT_TYPE = "storyforge.editing_project"

    val ID_PATTERN = Regex("^(ast|seq|trk|itm|sbd|sht|bt|sty|lnk|fx|mkr|trs|tseg|trn|txn|drf|dsn|dms|turn|art|shl)_[a-f0-9]{12}$")
    val ASSET_ID_PATTERN = Regex("^ast_[a-f0-9]{12}$")
    val ITEM_ID_PATTERN = Regex("^itm_[a-f0-9]{12}$")
    val TRACK_ID_PATTERN = Regex("^trk_[a-f0-9]{12}$")
    val SEQUENCE_ID_PATTERN = Regex("^seq_[a-f0-9]{12}$")
    val TRACK_TYPES = setOf("video", "audio", "subtitle", "overlay")
    val ASSET_TYPES = setOf("video", "audio", "image", "art_text")
    val TEXT_ROLES = setOf("subtitle", "title", "lower_third", "caption", "note")
    val MARKER_COLORS = setOf("yellow", "green", "blue", "red", "purple")
    val MARKER_ID_PATTERN = Regex("^mkr_[a-f0-9]{12}$")

    fun assetIdForMedia(mediaId: String): String = "ast_" + AnalysisJson.sha256Hex("asset:$mediaId").take(12)
    fun sequenceIdForProject(projectId: String): String = "seq_" + AnalysisJson.sha256Hex("sequence:$projectId").take(12)
    fun defaultTrackId(projectId: String, key: String): String = "trk_" + AnalysisJson.sha256Hex("track:$key:$projectId").take(12)

    const val BUILTIN_BGM_NAME = "内置 BGM"
    const val BUILTIN_BGM_RELATIVE_PATH = "assets/bgm/builtin_bgm.ogg"
    const val BUILTIN_BGM_DURATION_MS = 12_000

    fun builtinBgmAssetId(): String = "ast_" + AnalysisJson.sha256Hex("builtin_bgm:v1").take(12)

    /** Returns (volume 0..1, muted). Reads Android item-level audio extension first, then audio_envelope. */
    fun audioState(item: JsonObject): Pair<Double, Boolean> {
        val audio = item.objVal("audio")
        if (audio != null) {
            val volume = (audio.doubleVal("volume") ?: 1.0).coerceIn(0.0, 1.0)
            val muted = audio.boolVal("muted") ?: false
            return volume to muted
        }
        val env = item.arrVal("audio_envelope")
        if (env != null && env.isNotEmpty()) {
            val db = (env.lastOrNull() as? JsonObject)?.doubleVal("gain_db") ?: 0.0
            val volume = if (db <= -60.0) 0.0 else Math.pow(10.0, db / 20.0).coerceIn(0.0, 1.0)
            return volume to false
        }
        return 1.0 to false
    }

    /** Two-point envelope so PC validation accepts static gain on audio-track clips. */
    fun audioEnvelopeJson(durationMs: Int, effectiveVolume: Double): JsonArray {
        val gainDb = if (effectiveVolume <= 0.0001) -60.0 else (20.0 * Math.log10(effectiveVolume)).coerceIn(-60.0, 0.0)
        val end = max(1, durationMs)
        return JsonArray(listOf(
            buildJsonObject {
                put("at_ms", 0)
                put("gain_db", gainDb)
            },
            buildJsonObject {
                put("at_ms", end)
                put("gain_db", gainDb)
            },
        ))
    }

    fun resolutionFor(project: ProjectRecord): Pair<Int, Int> =
        if (project.orientation == "portrait") 1080 to 1920 else 1920 to 1080

    fun newSequence(project: ProjectRecord, now: String, revision: Int = 1): JsonObject {
        val (width, height) = resolutionFor(project)
        val seqId = sequenceIdForProject(project.id)
        val v1 = buildJsonObject {
            put("id", defaultTrackId(project.id, "v1"))
            put("type", "video")
            put("name", "V1")
            put("index", 0)
            put("state", defaultTrackState())
            put("items", JsonArray(emptyList()))
            put("effects", JsonArray(emptyList()))
        }
        val a1 = buildJsonObject {
            put("id", defaultTrackId(project.id, "a1"))
            put("type", "audio")
            put("name", "A1")
            put("index", 1)
            put("state", defaultTrackState())
            put("items", JsonArray(emptyList()))
            put("effects", JsonArray(emptyList()))
        }
        return buildJsonObject {
            put("id", seqId)
            put("name", "主序列")
            put("revision", revision)
            put("format", buildJsonObject {
                put("width", width)
                put("height", height)
                put("fps", 30)
                put("sample_rate", 48000)
                put("color_space", "sdr_rec709")
            })
            put("tracks", JsonArray(listOf(v1, a1)))
            put("storyboard_ref", JsonNull)
            put("effects", JsonArray(emptyList()))
            put("transitions", JsonArray(emptyList()))
            put("markers", JsonArray(emptyList()))
            put("linked_groups", JsonArray(emptyList()))
            put("locked", false)
            put("created_at", now)
            put("updated_at", now)
        }
    }

    fun defaultTrackState(): JsonObject = buildJsonObject {
        put("locked", false)
        put("hidden", false)
        put("muted", false)
        put("solo", false)
    }

    fun initialDocument(
        project: ProjectRecord,
        assets: List<AssetSyncInfo>,
        now: String,
        appVersion: String,
    ): JsonObject {
        val (width, height) = resolutionFor(project)
        return buildJsonObject {
            put("schema_version", SCHEMA_VERSION)
            put("document_type", DOCUMENT_TYPE)
            put("project_id", project.id)
            put("meta", buildJsonObject {
                put("name", project.name.take(120))
                put("revision", 1)
                put("created_at", now)
                put("updated_at", now)
                put("app_version", appVersion)
                put("created_by", "system")
                put("status", "active")
            })
            put("settings", buildJsonObject {
                put("default_fps", 30)
                put("default_resolution", buildJsonObject {
                    put("width", width)
                    put("height", height)
                })
                put("audio_sample_rate", 48000)
                put("color_space", "sdr_rec709")
                put("frame_snap", true)
                put("language", "zh-CN")
                put("default_text_style_id", JsonNull)
            })
            put("assets", buildJsonObject {
                put("revision", 1)
                put("items", JsonArray(assets.map { assetJson(it, null, now) }))
            })
            put("collections", JsonArray(emptyList()))
            put("fonts", JsonArray(emptyList()))
            put("text_styles", JsonArray(emptyList()))
            put("transcripts", JsonArray(emptyList()))
            put("storyboards", JsonArray(emptyList()))
            put("extensions", buildJsonObject {})
            put("sequences", JsonArray(listOf(newSequence(project, now))))
        }
    }

    private fun assetTypeFor(fileType: String): String = when (fileType) {
        "image" -> "image"
        "audio" -> "audio"
        "art_text" -> "art_text"
        else -> "video"
    }

    private fun normalizeRelativePath(raw: String): String? {
        val text = raw.trim().replace('\\', '/')
        if (text.isEmpty() || text.startsWith("/") || text.contains("..")) return null
        return text
    }

    private fun assetJson(info: AssetSyncInfo, existing: JsonObject?, now: String): JsonObject {
        val existingId = existing?.strVal("id")?.takeIf { ASSET_ID_PATTERN.matches(it) }
        val id = existingId ?: assetIdForMedia(info.mediaId)
        val createdAt = existing?.strVal("created_at") ?: now
        // Generated audio (recording/TTS) has no analysis run; keep the duration registered at save
        // time (or the previous probe/analysis duration) instead of resetting it to null on later syncs.
        val existingSource = existing?.objVal("source")
        val existingProbe = existingSource?.objVal("probe")
        val existingAnalysis = existing?.objVal("analysis")
        val existingLibrary = existingSource?.get("library")
        val existingKind = existingSource?.strVal("kind")?.takeIf { it == "library" }
        val probeDurationMs = info.durationMs ?: existingProbe?.intVal("duration_ms")
        val analysisDurationMs = info.durationMs ?: existingAnalysis?.intVal("duration_ms")
        val preservedName = if (existingKind == "library") existing?.strVal("name")?.takeIf { it.isNotBlank() } else null
        val candidate = buildJsonObject {
            put("id", id)
            put("name", (preservedName ?: info.fileName).take(255))
            put("type", assetTypeFor(info.fileType))
            put("source", buildJsonObject {
                put("kind", existingKind ?: "uploaded")
                put("media_id", info.mediaId)
                put("relative_path", normalizeRelativePath(info.relativePath)?.let { JsonPrimitive(it) } ?: JsonNull)
                put("sha256", info.sha256?.let { JsonPrimitive(it) } ?: JsonNull)
                put("size_bytes", info.fileSize)
                if (existingLibrary is JsonObject) put("library", existingLibrary)
                put("probe", buildJsonObject {
                    put("duration_ms", probeDurationMs?.let { JsonPrimitive(it) } ?: JsonNull)
                    put("width", existingProbe?.get("width") ?: JsonNull)
                    put("height", existingProbe?.get("height") ?: JsonNull)
                    put("rotation", existingProbe?.intVal("rotation") ?: 0)
                    put("has_audio", existingProbe?.get("has_audio") ?: JsonNull)
                    put("fps", existingProbe?.get("fps") ?: JsonNull)
                    put("vfr", existingProbe?.boolVal("vfr") ?: false)
                })
            })
            put("analysis", buildJsonObject {
                put("status", info.analysisStatus)
                put("run_id", info.analysisRunId?.let { JsonPrimitive(it) } ?: JsonNull)
                put("duration_ms", analysisDurationMs?.let { JsonPrimitive(it) } ?: JsonNull)
            })
            put("tags", existing?.arrVal("tags") ?: JsonArray(emptyList()))
            put("marked_ranges", existing?.arrVal("marked_ranges") ?: JsonArray(emptyList()))
            put("notes", existing?.arrVal("notes") ?: JsonArray(emptyList()))
            put("created_at", createdAt)
            put("updated_at", existing?.strVal("updated_at") ?: now)
        }
        if (existing == null) return candidate
        // Preserve user-ish extras the lite editor never touches.
        var merged = candidate
        for (key in listOf("flag", "rating", "text")) {
            existing[key]?.let { merged = merged.withKey(key, it) }
        }
        return if (merged.toString() == existing.toString()) existing else merged.withText("updated_at", now)
    }

    /** Syncs project name + media/analysis snapshot into the document; returns the same instance when unchanged. */
    fun syncDocument(
        doc: JsonObject,
        project: ProjectRecord,
        assets: List<AssetSyncInfo>,
        now: String,
        appVersion: String,
    ): JsonObject {
        var updated = doc
        var changed = false

        val meta = updated.objVal("meta") ?: buildJsonObject { }
        val currentName = meta.strVal("name")
        val wantedName = project.name.take(120)
        if (currentName != wantedName || meta.intVal("revision") == null) {
            updated = updated.withKey(
                "meta",
                meta.withKeys(mapOf(
                    "name" to JsonPrimitive(wantedName),
                    "revision" to JsonPrimitive(max(1, meta.intVal("revision") ?: 1)),
                    "app_version" to JsonPrimitive(appVersion),
                    "updated_at" to JsonPrimitive(now),
                )),
            )
            changed = true
        }

        val assetLib = updated.objVal("assets") ?: buildJsonObject { }
        val existingItems = assetLib.arrVal("items") ?: JsonArray(emptyList())
        val existingByMedia = HashMap<String, JsonObject>()
        val preserved = ArrayList<JsonObject>()
        for (element in existingItems) {
            val item = element as? JsonObject ?: continue
            val mediaId = item.objVal("source")?.strVal("media_id")
            if (mediaId == null) {
                preserved.add(item)
                continue
            }
            existingByMedia[mediaId] = item
        }
        val newItems = ArrayList<JsonObject>()
        var assetsChanged = false
        for (info in assets) {
            val existing = existingByMedia[info.mediaId]
            var core = assetJson(info, existing, now)
            if (existing != null) {
                val mergedSource = existing.objVal("source")?.withKeys(core.objVal("source") ?: JsonObject(emptyMap()))
                if (mergedSource != null && core.objVal("source") != null) {
                    core = core.withKey("source", mergedSource)
                }
                // Keep previously probed fields (e.g. audio duration registered at recording/TTS save,
                // width/height from earlier runs) when the incoming snapshot has no value for them.
                val existingProbe = existing.objVal("source")?.objVal("probe")
                val coreProbe = core.objVal("source")?.objVal("probe")
                if (existingProbe != null && coreProbe != null) {
                    var mergedProbe: JsonObject = coreProbe
                    for ((key, value) in existingProbe) {
                        val current = coreProbe[key]
                        if (current == null || (current is JsonNull && value !is JsonNull)) {
                            mergedProbe = mergedProbe.withKey(key, value)
                        }
                    }
                    val coreSource: JsonObject = core.objVal("source") ?: JsonObject(emptyMap())
                    core = core.withKey("source", coreSource.withKey("probe", mergedProbe))
                }
            }
            val next = if (existing != null) existing.withKeys(core) else core
            if (existing == null || next.toString() != existing.toString()) assetsChanged = true
            newItems.add(next)
        }
        for (item in preserved) newItems.add(item)
        if (newItems.size != existingItems.size) assetsChanged = true
        if (assetsChanged) {
            val revision = max(1, assetLib.intVal("revision") ?: 1) + 1
            updated = updated.withKey(
                "assets",
                assetLib.withKeys(mapOf("revision" to JsonPrimitive(revision), "items" to JsonArray(newItems))),
            )
            changed = true
        }

        val sequences = updated.arrVal("sequences")
        if (sequences == null || sequences.isEmpty()) {
            updated = updated.withKey("sequences", JsonArray(listOf(newSequence(project, now))))
            changed = true
        }

        if (!changed) return doc
        val updatedMeta = updated.objVal("meta") ?: JsonObject(emptyMap())
        return updated.withKey("meta", updatedMeta.withText("updated_at", now))
    }

    // --- structure helpers ---------------------------------------------------

    fun firstSequence(doc: JsonObject): JsonObject? = doc.arrVal("sequences")?.firstOrNull() as? JsonObject

    fun storyboardFor(doc: JsonObject): JsonObject? {
        val seq = firstSequence(doc) ?: return null
        val ref = seq.objVal("storyboard_ref") ?: return null
        val id = ref.strVal("id") ?: return null
        val boards = doc.arrVal("storyboards") ?: return null
        return boards.firstOrNull { (it as? JsonObject)?.strVal("id") == id } as? JsonObject
    }

    fun itemDurationMs(item: JsonObject): Int {
        return when (item.strVal("kind") ?: "clip") {
            "text" -> max(0, item.intVal("duration_ms") ?: 0)
            "clip" -> {
                val source = item.objVal("source") ?: return 0
                val inMs = source.intVal("in_ms") ?: 0
                val outMs = source.intVal("out_ms") ?: 0
                val speed = (item.doubleVal("speed") ?: 1.0).takeIf { it > 0.0 } ?: 1.0
                SpeedCurveSupport.durationMs(inMs, outMs, speed, item["speed_curve"])
            }
            else -> max(0, item.intVal("duration_ms") ?: 0)
        }
    }

    fun itemEndMs(item: JsonObject): Int = max(0, item.intVal("timeline_start_ms") ?: 0) + itemDurationMs(item)

    fun sequenceDurationMs(doc: JsonObject): Int {
        var maxEnd = 0
        val seq = firstSequence(doc) ?: return 0
        val tracks = seq.arrVal("tracks") ?: return 0
        for (trackElement in tracks) {
            val track = trackElement as? JsonObject ?: continue
            val items = track.arrVal("items") ?: continue
            for (itemElement in items) {
                val item = itemElement as? JsonObject ?: continue
                if (item.boolVal("enabled") == false) continue
                maxEnd = max(maxEnd, itemEndMs(item))
            }
        }
        return maxEnd
    }

    fun videoTrack(doc: JsonObject): JsonObject? {
        val seq = firstSequence(doc) ?: return null
        val tracks = seq.arrVal("tracks") ?: return null
        return tracks.mapNotNull { it as? JsonObject }.firstOrNull { it.strVal("type") == "video" }
    }

    /** Normalized marker view for the workbench projection, preserving unknown marker fields. */
    fun markerView(marker: JsonObject): JsonObject = buildJsonObject {
        for ((key, value) in marker) {
            if (key !in setOf("id", "time_ms", "name", "color", "note", "item_id", "created_at")) {
                put(key, value)
            }
        }
        put("id", marker.strVal("id") ?: "")
        put("time_ms", marker.intVal("time_ms") ?: 0)
        put("name", marker.strVal("name") ?: "标记")
        put("color", marker.strVal("color") ?: "yellow")
        put("note", marker.strVal("note")?.let { JsonPrimitive(it) } ?: JsonNull)
        put("item_id", marker.strVal("item_id")?.let { JsonPrimitive(it) } ?: JsonNull)
        marker.strVal("created_at")?.let { put("created_at", it) }
    }

    fun markersOfSequence(seq: JsonObject): List<JsonObject> =
        (seq.arrVal("markers") ?: JsonArray(emptyList()))
            .mapNotNull { it as? JsonObject }
            .sortedWith(compareBy<JsonObject>({ it.intVal("time_ms") ?: 0 }, { it.strVal("id") ?: "" }))

    // --- read models ---------------------------------------------------------

    fun storyboardSummary(storyboard: JsonObject?): JsonObject? {
        if (storyboard == null) return null
        return buildJsonObject {
            put("id", storyboard.strVal("id") ?: "")
            put("revision", storyboard.intVal("revision") ?: 1)
            put("name", storyboard.strVal("name") ?: "故事板")
            put("target_duration_ms", storyboard.intVal("target_duration_ms") ?: 0)
            storyboard.arrVal("duration_range_ms")?.let { put("duration_range_ms", it) }
            storyboard.strVal("brief")?.takeIf { it.isNotBlank() }?.let { put("brief", it.take(400)) }
            storyboard.arrVal("beats")?.let { beats -> put("beats", JsonArray(beats.mapNotNull { it as? JsonObject })) }
            storyboard.objVal("constraints")?.let { put("constraints", it) }
            put("status", storyboard.strVal("status") ?: "draft")
        }
    }

    fun projection(doc: JsonObject, draftId: String?, isDraft: Boolean): JsonObject {
        val meta = doc.objVal("meta") ?: JsonObject(emptyMap())
        val seq = firstSequence(doc)
        val duration = sequenceDurationMs(doc)
        val assets = ArrayList<JsonObject>()
        val assetNames = HashMap<String, String>()
        val assetTypes = HashMap<String, String>()
        val assetDurations = HashMap<String, Int?>()
        val assetMediaIds = HashMap<String, String?>()
        (doc.objVal("assets")?.arrVal("items") ?: JsonArray(emptyList())).forEach { element ->
            val asset = element as? JsonObject ?: return@forEach
            val id = asset.strVal("id") ?: return@forEach
            val name = asset.strVal("name") ?: ""
            val type = asset.strVal("type") ?: "video"
            val probeDuration = asset.objVal("source")?.objVal("probe")?.intVal("duration_ms")
            val analysis = asset.objVal("analysis")
            val analysisDuration = analysis?.intVal("duration_ms")
            assetNames[id] = name
            assetTypes[id] = type
            assetDurations[id] = analysisDuration ?: probeDuration
            assetMediaIds[id] = asset.objVal("source")?.strVal("media_id")
            assets.add(buildJsonObject {
                put("asset_id", id)
                put("media_id", asset.objVal("source")?.strVal("media_id")?.let { JsonPrimitive(it) } ?: JsonNull)
                put("name", name)
                put("type", type)
                put("duration_ms", (analysisDuration ?: probeDuration)?.let { JsonPrimitive(it) } ?: JsonNull)
                put("analysis_status", analysis?.strVal("status") ?: "missing")
                put("analysis_run_id", analysis?.strVal("run_id")?.let { JsonPrimitive(it) } ?: JsonNull)
                put("library", asset.objVal("source")?.get("library") ?: JsonNull)
                put("art_text", if (type == "art_text") (asset["text"] ?: JsonNull) else JsonNull)
                put("tags", asset.arrVal("tags") ?: JsonArray(emptyList()))
            })
        }

        val trackViews = ArrayList<JsonObject>()
        var videoClips = 0
        var audioClips = 0
        var textCount = 0
        var overlayCount = 0
        var itemCount = 0
        val trackArray = seq?.arrVal("tracks") ?: JsonArray(emptyList())
        for (trackElement in trackArray) {
            val track = trackElement as? JsonObject ?: continue
            val trackId = track.strVal("id") ?: ""
            val trackType = track.strVal("type") ?: "video"
            val items = ArrayList<JsonObject>()
            (track.arrVal("items") ?: JsonArray(emptyList())).forEach { itemElement ->
                val item = itemElement as? JsonObject ?: return@forEach
                val kind = item.strVal("kind") ?: "clip"
                val itemStart = max(0, item.intVal("timeline_start_ms") ?: 0)
                val itemDuration = itemDurationMs(item)
                val view = buildJsonObject {
                    put("id", item.strVal("id") ?: "")
                    put("kind", kind)
                    put("track_id", trackId)
                    put("track_type", trackType)
                    put("timeline_start_ms", itemStart)
                    put("duration_ms", itemDuration)
                    put("end_ms", itemStart + itemDuration)
                    put("enabled", item.boolVal("enabled") ?: true)
                    item.strVal("beat_id")?.let { put("beat_id", it) }
                    item.strVal("shot_id")?.let { put("shot_id", it) }
                    put("linked_group_id", item["linked_group_id"] ?: JsonNull)
                    item.objVal("provenance")?.let { put("provenance", it) }
                    item.strVal("name")?.let { put("name", it) }
                    val projectedEffects = (item.arrVal("effects") ?: JsonArray(emptyList())).mapNotNull { effectElement ->
                        val effect = effectElement as? JsonObject ?: return@mapNotNull null
                        buildJsonObject {
                            put("id", effect.strVal("id") ?: "")
                            put("type", effect.strVal("type") ?: "")
                            put("enabled", effect.boolVal("enabled") ?: true)
                            put("params", buildJsonObject {
                                effect.objVal("params")?.forEach { (name, valueElement) ->
                                    val value = when (valueElement) {
                                        is JsonObject -> valueElement["value"] ?: JsonNull
                                        else -> valueElement
                                    }
                                    put(name, value)
                                }
                            })
                        }
                    }
                    put("effects", JsonArray(projectedEffects))
                    if (kind == "clip") {
                        val source = item.objVal("source")
                        val assetId = source?.strVal("asset_id") ?: ""
                        put("asset_id", assetId)
                        put("asset_name", assetNames[assetId] ?: "")
                        put("asset_type", assetTypes[assetId] ?: "video")
                        put("asset_duration_ms", assetDurations[assetId]?.let { JsonPrimitive(it) } ?: JsonNull)
                        put("media_id", assetMediaIds[assetId]?.let { JsonPrimitive(it) } ?: JsonNull)
                        put("source_in_ms", source?.intVal("in_ms") ?: 0)
                        put("source_out_ms", source?.intVal("out_ms") ?: 0)
                        put("speed", item.doubleVal("speed") ?: 1.0)
                        val projectedCurve = (item["speed_curve"] as? JsonObject)?.let { SpeedCurveSupport.normalizeCurve(it) }
                        put("speed_curve", projectedCurve ?: JsonNull)
                        put("fade_in_ms", item.intVal("fade_in_ms") ?: 0)
                        put("fade_out_ms", item.intVal("fade_out_ms") ?: 0)
                        put("audio_envelope", AudioSupport.projectEnvelope(item))
                        put("audio_gain_db", AudioSupport.audioGainDb(item))
                        val (volume, muted) = audioState(item)
                        put("volume", volume)
                        put("muted", muted)
                        put("transform", TransformSupport.projectedTransform(item.objVal("transform")))
                    } else if (kind == "text") {
                        val text = item.objVal("text")
                        val role = text?.strVal("role") ?: "subtitle"
                        put("content", text?.strVal("content") ?: "")
                        put("role", role)
                        put(
                            "style",
                            TextStyleSupport.normalizeStyle(TextStyleSupport.resolveEffectiveStyle(doc, text), role),
                        )
                        text?.strVal("style_id")?.let { put("style_id", it) }
                        put("transform", TransformSupport.projectedTransform(item.objVal("transform")))
                    } else if (kind == "overlay") {
                        val artText = item.objVal("art_text")
                        if (artText != null) {
                            val templateId = artText.strVal("template_asset_id") ?: ""
                            put("asset_id", "")
                            put("asset_name", assetNames[templateId] ?: "")
                            put("asset_type", "art_text")
                            put("art_text", artText)
                        } else {
                            val assetId = item.strVal("asset_id") ?: ""
                            put("asset_id", assetId)
                            put("asset_name", assetNames[assetId] ?: "")
                            put("asset_type", assetTypes[assetId] ?: "image")
                            put("art_text", JsonNull)
                        }
                        put("fit", OverlaySupport.fitOf(item))
                        put("blend_mode", OverlaySupport.blendOf(item))
                        put("transform", OverlaySupport.projectedTransform(item.objVal("transform")))
                    }
                }
                if (kind == "clip") {
                    if (trackType == "audio") audioClips += 1 else videoClips += 1
                } else if (kind == "text") {
                    textCount += 1
                } else if (kind == "overlay") {
                    overlayCount += 1
                }
                itemCount += 1
                items.add(view)
            }
            trackViews.add(buildJsonObject {
                put("id", trackId)
                put("type", trackType)
                put("name", track.strVal("name") ?: "")
                put("index", track.intVal("index") ?: 0)
                put("state", TrackStateSupport.normalize(track.objVal("state")))
                put("item_count", items.size)
                put("items", JsonArray(items))
            })
        }

        val boundStoryboard = storyboardFor(doc)
        val projectionStoryboard = if (seq != null && boundStoryboard != null) {
            StoryboardSupport.detailView(doc, seq, boundStoryboard)
        } else {
            storyboardSummary(boundStoryboard)
        }
        val storyboardViews = (doc.arrVal("storyboards") ?: JsonArray(emptyList()))
            .mapNotNull { it as? JsonObject }
            .map { StoryboardSupport.detailView(doc, seq, it) }
        val sequenceView = if (seq == null) JsonNull else buildJsonObject {
            put("id", seq.strVal("id") ?: "")
            put("name", seq.strVal("name") ?: "")
            put("revision", seq.intVal("revision") ?: 1)
            put("duration_ms", duration)
            put("locked", seq.boolVal("locked") ?: false)
            if (seq.objVal("format") != null) put("format", seq.objVal("format")!!)
            put("storyboard_ref", seq["storyboard_ref"] ?: JsonNull)
            if (projectionStoryboard != null) {
                put("storyboard", projectionStoryboard)
            } else {
                put("storyboard", JsonNull)
            }
            put("tracks", JsonArray(trackViews))
            put("transitions", JsonArray(seq.arrVal("transitions") ?: JsonArray(emptyList())))
            put("linked_groups", JsonArray(seq.arrVal("linked_groups") ?: JsonArray(emptyList())))
            put("markers", JsonArray(markersOfSequence(seq).map { markerView(it) }))
        }

        return buildJsonObject {
            put("project_id", doc.strVal("project_id") ?: "")
            put("schema_version", doc.strVal("schema_version") ?: SCHEMA_VERSION)
            put("document_type", doc.strVal("document_type") ?: DOCUMENT_TYPE)
            put("name", meta.strVal("name") ?: "")
            put("revision", meta.intVal("revision") ?: 1)
            put("updated_at", meta.strVal("updated_at") ?: "")
            put("is_draft", isDraft)
            put("draft_id", draftId?.let { JsonPrimitive(it) } ?: JsonNull)
            put("duration_ms", duration)
            put("sequence", sequenceView)
            put("storyboards", JsonArray(storyboardViews))
            put("assets", JsonArray(assets))
            put("fonts", doc.arrVal("fonts") ?: JsonArray(emptyList()))
            put("counts", buildJsonObject {
                put("video_clips", videoClips)
                put("audio_clips", audioClips)
                put("text_items", textCount)
                put("overlay_items", overlayCount)
                put("items", itemCount)
            })
        }
    }

    fun timelineSummary(doc: JsonObject): JsonObject {
        val seq = firstSequence(doc) ?: return buildJsonObject { put("empty", true) }
        val items = ArrayList<JsonObject>()
        val trackViews = ArrayList<JsonObject>()
        val assetNames = HashMap<String, String>()
        val assetList = ArrayList<JsonObject>()
        (doc.objVal("assets")?.arrVal("items") ?: JsonArray(emptyList())).forEach { element ->
            val asset = element as? JsonObject ?: return@forEach
            val id = asset.strVal("id") ?: return@forEach
            val name = asset.strVal("name") ?: ""
            assetNames[id] = name
            val probeDuration = asset.objVal("source")?.objVal("probe")?.intVal("duration_ms")
            val analysis = asset.objVal("analysis")
            assetList.add(buildJsonObject {
                put("asset_id", id)
                put("name", name)
                put("type", asset.strVal("type") ?: "video")
                put("duration_ms", (analysis?.intVal("duration_ms") ?: probeDuration)?.let { JsonPrimitive(it) } ?: JsonNull)
                put("analysis_status", analysis?.strVal("status") ?: "missing")
            })
        }
        var videoClips = 0
        var subtitleCount = 0
        var audioClips = 0
        val videoSpans = ArrayList<IntArray>()
        val tracks = seq.arrVal("tracks") ?: JsonArray(emptyList())
        for (trackElement in tracks) {
            val track = trackElement as? JsonObject ?: continue
            val trackId = track.strVal("id") ?: ""
            val trackType = track.strVal("type") ?: "video"
            val trackName = track.strVal("name") ?: ""
            val trackItems = track.arrVal("items") ?: JsonArray(emptyList())
            val normalizedTrackState = TrackStateSupport.normalize(track.objVal("state"))
            trackViews.add(buildJsonObject {
                put("id", trackId)
                put("type", trackType)
                put("name", trackName)
                put("index", track.intVal("index") ?: 0)
                put("item_count", trackItems.size)
                put("locked", normalizedTrackState.boolVal("locked") ?: false)
                put("state", normalizedTrackState)
            })
            for (itemElement in trackItems) {
                val item = itemElement as? JsonObject ?: continue
                val kind = item.strVal("kind") ?: "clip"
                val itemStart = max(0, item.intVal("timeline_start_ms") ?: 0)
                val itemDuration = itemDurationMs(item)
                val end = itemStart + itemDuration
                if (item.boolVal("enabled") != false) {
                    if (kind == "clip" && trackType == "video") {
                        videoClips += 1
                        videoSpans.add(intArrayOf(itemStart, end))
                    } else if (kind == "clip" && trackType == "audio") {
                        audioClips += 1
                    } else if (kind == "text") {
                        subtitleCount += 1
                    }
                }
                items.add(buildJsonObject {
                    put("id", item.strVal("id") ?: "")
                    put("kind", kind)
                    put("track_id", trackId)
                    put("track_type", trackType)
                    put("timeline_start_ms", itemStart)
                    put("duration_ms", itemDuration)
                    put("end_ms", end)
                    put("enabled", item.boolVal("enabled") ?: true)
                    if (kind == "clip") {
                        val source = item.objVal("source")
                        val assetId = source?.strVal("asset_id") ?: ""
                        put("asset_id", assetId)
                        put("asset_name", assetNames[assetId] ?: "")
                        put("source_in_ms", source?.intVal("in_ms") ?: 0)
                        put("source_out_ms", source?.intVal("out_ms") ?: 0)
                        put("speed", item.doubleVal("speed") ?: 1.0)
                    } else if (kind == "text") {
                        put("content", item.objVal("text")?.strVal("content") ?: "")
                        put("role", item.objVal("text")?.strVal("role") ?: "subtitle")
                    } else if (kind == "overlay") {
                        val assetId = item.strVal("asset_id") ?: ""
                        put("asset_id", assetId)
                        put("asset_name", assetNames[assetId] ?: "")
                        put("fit", OverlaySupport.fitOf(item))
                        put("blend_mode", OverlaySupport.blendOf(item))
                    }
                    item.strVal("beat_id")?.let { put("beat_id", it) }
                    item.strVal("shot_id")?.let { put("shot_id", it) }
                    put("linked_group_id", item["linked_group_id"] ?: JsonNull)
                })
            }
        }
        videoSpans.sortBy { it[0] }
        val gaps = ArrayList<JsonArray>()
        var cursor = 0
        for (span in videoSpans) {
            if (span[0] > cursor) gaps.add(JsonArray(listOf(JsonPrimitive(cursor), JsonPrimitive(span[0]))))
            cursor = max(cursor, span[1])
        }
        val duration = sequenceDurationMs(doc)
        val storyboard = storyboardFor(doc)
        val storyboardView = if (storyboard == null) JsonNull else {
            val detail = StoryboardSupport.detailView(doc, seq, storyboard)
            val beatViews = (detail.arrVal("beats") ?: JsonArray(emptyList())).mapNotNull { el ->
                val beat = el as? JsonObject ?: return@mapNotNull null
                val beatId = beat.strVal("id") ?: ""
                val landed = items.count { it.strVal("beat_id") == beatId && it.strVal("kind") == "clip" }
                beat.withInt("landed_clips", landed)
            }
            detail.withKey("beats", JsonArray(beatViews))
        }
        return buildJsonObject {
            put("sequence_id", seq.strVal("id") ?: "")
            put("revision", seq.intVal("revision") ?: 1)
            put("duration_ms", duration)
            put("desired_sequence_revision", seq.intVal("revision") ?: 1)
            put("video_clip_count", videoClips)
            put("audio_clip_count", audioClips)
            put("subtitle_count", subtitleCount)
            put("video_gaps", JsonArray(gaps))
            put("tracks", JsonArray(trackViews))
            put("items", JsonArray(items))
            put("storyboard", storyboardView)
            put("assets", JsonArray(assetList))
            put("is_empty", items.isEmpty())
        }
    }

    /** Adds/replaces a storyboard in the document and binds it to the main sequence. */
    fun attachStoryboard(doc: JsonObject, storyboard: JsonObject): JsonObject {
        val id = storyboard.strVal("id") ?: return doc
        val revision = storyboard.intVal("revision") ?: 1
        val existing = doc.arrVal("storyboards") ?: JsonArray(emptyList())
        val replaced = existing.filterNot { (it as? JsonObject)?.strVal("id") == id } + storyboard
        val withBoards = doc.withKey("storyboards", JsonArray(replaced))
        val sequences = withBoards.arrVal("sequences") ?: return withBoards
        val now = TimeUtil.nowIso()
        val newSequences = JsonArray(sequences.mapIndexed { index, element ->
            if (index != 0) element else {
                val seq = element as? JsonObject ?: return@mapIndexed element
                seq.withKeys(
                    mapOf(
                        "storyboard_ref" to buildJsonObject {
                            put("id", id)
                            put("revision", revision)
                        },
                        "revision" to JsonPrimitive(max(1, seq.intVal("revision") ?: 1) + 1),
                        "updated_at" to JsonPrimitive(now),
                    ),
                )
            }
        })
        val meta = withBoards.objVal("meta") ?: JsonObject(emptyMap())
        return withBoards.withKeys(
            mapOf(
                "sequences" to newSequences,
                "meta" to meta.withText("updated_at", now),
            ),
        )
    }

    // --- validation ----------------------------------------------------------

    fun validate(doc: JsonObject): List<String> {
        val issues = ArrayList<String>()
        if (doc.strVal("schema_version") != SCHEMA_VERSION) issues.add("schema_version 应为 $SCHEMA_VERSION")
        if (doc.strVal("document_type") != DOCUMENT_TYPE) issues.add("document_type 非法")
        if (doc.strVal("project_id").isNullOrBlank()) issues.add("缺少 project_id")
        val meta = doc.objVal("meta")
        if (meta == null) {
            issues.add("缺少 meta")
        } else {
            if (meta.strVal("name").isNullOrBlank()) issues.add("meta.name 不能为空")
            if ((meta.intVal("revision") ?: 0) < 1) issues.add("meta.revision 必须 ≥ 1")
            if (meta.strVal("created_at").isNullOrBlank()) issues.add("meta.created_at 不能为空")
            if (meta.strVal("updated_at").isNullOrBlank()) issues.add("meta.updated_at 不能为空")
        }
        val assets = doc.objVal("assets")?.arrVal("items") ?: JsonArray(emptyList())
        val assetMap = LinkedHashMap<String, JsonObject>()
        val assetIds = HashSet<String>()
        for (element in assets) {
            val asset = element as? JsonObject ?: run {
                issues.add("assets.items 含非对象项")
                continue
            }
            val id = asset.strVal("id") ?: ""
            if (!ASSET_ID_PATTERN.matches(id)) issues.add("asset id 非法：$id")
            if (!assetIds.add(id)) issues.add("asset id 重复：$id")
            if (asset.strVal("name").isNullOrBlank()) issues.add("asset 缺少 name：$id")
            val type = asset.strVal("type") ?: ""
            if (type !in ASSET_TYPES) issues.add("asset type 非法：$id -> $type")
            assetMap[id] = asset
        }
        val fontIds = HashSet<String>()
        when (val fontsElement = doc["fonts"]) {
            null, is JsonNull -> Unit
            !is JsonArray -> issues.add("fonts 必须是数组")
            else -> for (element in fontsElement) {
                val font = element as? JsonObject
                if (font == null) {
                    issues.add("fonts 含非对象项")
                    continue
                }
                val fontId = font.strVal("id") ?: ""
                if (!FontSupport.FONT_ID_PATTERN.matches(fontId)) issues.add("font id 非法：$fontId")
                if (!fontIds.add(fontId)) issues.add("font id 重复：$fontId")
                val name = font.strVal("name")
                if (name.isNullOrBlank() || name.length > 120) issues.add("font name 必须为 1–120 个字符：$fontId")
                val family = font.strVal("family")
                if (family.isNullOrBlank() || family.length > 120) issues.add("font family 必须为 1–120 个字符：$fontId")
                val relPath = font.strVal("relative_path")
                if (relPath.isNullOrBlank() || normalizeRelativePath(relPath) == null) {
                    issues.add("字体路径必须是项目内相对路径：$fontId")
                }
                val format = font.strVal("format")
                if (format.isNullOrBlank() || format.length > 16) issues.add("font format 非法：$fontId")
                val size = font["size_bytes"]
                val sizeValue = (size as? JsonPrimitive)?.takeIf { !it.isString }?.content?.toLongOrNull()
                if (sizeValue == null || sizeValue < 0L) issues.add("font size_bytes 必须 ≥ 0：$fontId")
                if (font.strVal("sha256").isNullOrBlank()) issues.add("font 缺少 sha256：$fontId")
                if (font.strVal("created_at").isNullOrBlank()) issues.add("font 缺少 created_at：$fontId")
                if (font.strVal("updated_at").isNullOrBlank()) issues.add("font 缺少 updated_at：$fontId")
            }
        }
        val styleIds = HashSet<String>()
        val styleElements = doc["text_styles"]
        if (styleElements != null && styleElements !is JsonArray && styleElements !is JsonNull) {
            issues.add("text_styles 必须是数组")
        }
        if (styleElements is JsonArray) {
            for (element in styleElements) {
                val style = element as? JsonObject
                if (style == null) {
                    issues.add("text_styles 含非对象项")
                    continue
                }
                val styleId = style.strVal("id") ?: ""
                if (!TextStyleSupport.STYLE_ID_PATTERN.matches(styleId)) issues.add("text style id 非法：$styleId")
                if (!styleIds.add(styleId)) issues.add("text style id 重复：$styleId")
                if (style.strVal("name").isNullOrBlank()) issues.add("text style 缺少 name：$styleId")
                issues.addAll(TextStyleSupport.validateStyle(style, "text_styles[$styleId]"))
                val fontId = style.objVal("font")?.strVal("asset_id")
                if (!fontId.isNullOrBlank() && fontId !in fontIds) {
                    issues.add("文本样式引用的字体不存在：$styleId")
                }
            }
        }
        doc.objVal("settings")?.let { settings ->
            when (val element = settings["default_text_style_id"]) {
                null, is JsonNull -> Unit
                is JsonPrimitive -> {
                    if (!element.isString) {
                        issues.add("settings.default_text_style_id 必须是字符串或 null")
                    } else if (element.content !in styleIds) {
                        issues.add("settings.default_text_style_id 指向不存在的样式")
                    }
                }
                else -> issues.add("settings.default_text_style_id 必须是字符串或 null")
            }
        }
        issues.addAll(StoryboardSupport.validateStoryboards(doc))
        val sequence = firstSequence(doc)
        if (sequence == null) {
            issues.add("缺少 sequence")
        } else {
            val seqId = sequence.strVal("id") ?: ""
            if (!SEQUENCE_ID_PATTERN.matches(seqId)) issues.add("sequence id 非法：$seqId")
            if ((sequence.intVal("revision") ?: 0) < 1) issues.add("sequence.revision 必须 ≥ 1")
            issues.addAll(StoryboardSupport.validateSequenceRef(sequence, doc))
            val trackIds = HashSet<String>()
            val itemIds = HashSet<String>()
            val effectIds = HashSet<String>()
            val transitionTrackTypes = HashMap<String, String>()
            val transitionItems = HashMap<String, TransitionSupport.ItemRef>()
            val linkedItems = LinkedHashMap<String, LinkedGroupSupport.ItemInfo>()
            val tracks = sequence.arrVal("tracks") ?: JsonArray(emptyList())
            for (trackElement in tracks) {
                val track = trackElement as? JsonObject ?: continue
                val trackId = track.strVal("id") ?: ""
                if (!TRACK_ID_PATTERN.matches(trackId)) issues.add("track id 非法：$trackId")
                transitionTrackTypes[trackId] = track.strVal("type") ?: ""
                if (!trackIds.add(trackId)) issues.add("track id 重复：$trackId")
                val type = track.strVal("type") ?: ""
                if (type !in TRACK_TYPES) issues.add("track type 非法：$trackId -> $type")
                if (track.strVal("name").isNullOrBlank()) issues.add("track 缺少 name：$trackId")
                if ((track.intVal("index") ?: -1) < 0) issues.add("track.index 非法：$trackId")
                issues.addAll(TrackStateSupport.validateState(track["state"], "track[$trackId].state"))
                val items = track.arrVal("items") ?: JsonArray(emptyList())
                val spans = ArrayList<IntArray>()
                for (itemElement in items) {
                    val item = itemElement as? JsonObject ?: continue
                    val itemId = item.strVal("id") ?: ""
                    if (!ITEM_ID_PATTERN.matches(itemId)) issues.add("item id 非法：$itemId")
                    if (!itemIds.add(itemId)) issues.add("item id 重复：$itemId")
                    val kind = item.strVal("kind") ?: "clip"
                    val linkedElement = item["linked_group_id"]
                    val linkedGroupIdValue: String? = when {
                        linkedElement == null || linkedElement is JsonNull -> null
                        linkedElement is JsonPrimitive && linkedElement.isString &&
                            LinkedGroupSupport.ID_PATTERN.matches(linkedElement.content) -> linkedElement.content
                        else -> {
                            issues.add("item linked_group_id 非法：$itemId")
                            null
                        }
                    }
                    val shotElement = item["shot_id"]
                    if (shotElement != null && shotElement !is JsonNull) {
                        val shotRef = (shotElement as? JsonPrimitive)?.takeIf { it.isString }?.content
                        if (shotRef == null || !StoryboardSupport.SHOT_ID_PATTERN.matches(shotRef)) {
                            issues.add("item shot_id 非法：$itemId")
                        }
                    }
                    val start = item.intVal("timeline_start_ms")
                    if (start == null || start < 0) issues.add("item 缺少合法 timeline_start_ms：$itemId")
                    val duration = itemDurationMs(item)
                    if (duration <= 0) issues.add("item 时长必须 > 0：$itemId")
                    if (start != null && start >= 0 && duration > 0) {
                        transitionItems[itemId] = TransitionSupport.ItemRef(
                            id = itemId,
                            trackId = trackId,
                            kind = kind,
                            startMs = start,
                            endMs = start + duration,
                        )
                    }
                    issues.addAll(
                        TransformSupport.validateTransform(
                            item["transform"],
                            max(0, duration),
                            "item[$itemId].transform",
                        ),
                    )
                    val effectsElement = item["effects"]
                    if (effectsElement != null) {
                        if (effectsElement !is JsonArray) {
                            issues.add("effects 必须是数组：$itemId")
                        } else {
                            val target = FilterCatalog.targetKind(type, kind)
                            for (effectElement in effectsElement) {
                                val effect = effectElement as? JsonObject
                                if (effect == null) {
                                    issues.add("effects 含非对象项：$itemId")
                                    continue
                                }
                                issues.addAll(FilterCatalog.validateEffect(effect, target, effectIds))
                            }
                        }
                    }
                    if (kind == "clip") {
                        val source = item.objVal("source")
                        val assetId = source?.strVal("asset_id") ?: ""
                        val asset = assetMap[assetId]
                        if (asset == null) {
                            issues.add("clip 引用了不存在的素材：$itemId -> $assetId")
                        } else {
                            val inMs = source?.intVal("in_ms") ?: -1
                            val outMs = source?.intVal("out_ms") ?: -1
                            if (inMs < 0 || outMs <= inMs) issues.add("clip 源区间非法：$itemId [$inMs,$outMs]")
                            val knownDuration = asset.objVal("source")?.objVal("probe")?.intVal("duration_ms")
                                ?: asset.objVal("analysis")?.intVal("duration_ms")
                            if (asset.strVal("type") != "image" && knownDuration != null && outMs > knownDuration) {
                                issues.add("clip 源出点超过素材时长：$itemId ($outMs > $knownDuration)")
                            }
                            if (type != "video" && type != "audio") issues.add("clip 只能位于视频/音频轨：$itemId")
                            val assetType = asset.strVal("type")
                            if (type == "video" && assetType == "audio") issues.add("音频素材不能进视频轨：$itemId")
                        }
                        val speed = item.doubleVal("speed") ?: 1.0
                        if (speed < 0.25 || speed > 4.0) issues.add("clip speed 超出范围：$itemId -> $speed")
                        when (val curveElement = item["speed_curve"]) {
                            null, is JsonNull -> Unit
                            is JsonObject -> issues.addAll(
                                SpeedCurveSupport.validateCurve(curveElement, "clip[$itemId].speed_curve"),
                            )
                            else -> issues.add("clip speed_curve 必须为对象或 null：$itemId")
                        }
                        item.objVal("audio")?.let { audio ->
                            audio.doubleVal("volume")?.let { vol ->
                                if (vol < 0.0 || vol > 1.0) issues.add("clip 音量需在 0–1：$itemId")
                            }
                            if (audio["muted"] != null && audio.boolVal("muted") == null) {
                                issues.add("clip muted 必须为布尔值：$itemId")
                            }
                        }
                        issues.addAll(AudioSupport.validateAudioControls(item, type, duration, "clip[$itemId]"))
                    } else if (kind == "text") {
                        val text = item.objVal("text")
                        if (text?.strVal("content").isNullOrBlank()) issues.add("text 内容为空：$itemId")
                        val role = text?.strVal("role") ?: "subtitle"
                        if (role !in TEXT_ROLES) issues.add("text role 非法：$itemId -> $role")
                        if (type != "subtitle" && type != "overlay") issues.add("text 只能位于字幕/叠加轨：$itemId")
                        when (val styleElement = text?.get("style")) {
                            null, is JsonNull -> Unit
                            is JsonObject -> issues.addAll(
                                TextStyleSupport.validateStyle(styleElement, "text[$itemId].style"),
                            )
                            else -> issues.add("text style 必须为对象：$itemId")
                        }
                        val styleIdElement = text?.get("style_id")
                        if (styleIdElement != null && styleIdElement !is JsonNull) {
                            val sid = (styleIdElement as? JsonPrimitive)?.takeIf { it.isString }?.content
                            if (sid == null) {
                                issues.add("text style_id 必须是字符串：$itemId")
                            } else if (sid !in styleIds) {
                                issues.add("text style_id 指向不存在的样式：$itemId -> $sid")
                            }
                        }
                    } else if (kind == "overlay") {
                        issues.addAll(OverlaySupport.validateOverlayItem(item, type, assetMap))
                    }
                    if (item.boolVal("enabled") != false && start != null && duration > 0) {
                        val newStart = start
                        val newEnd = start + duration
                        for (span in spans) {
                            if (newStart < span[1] && newEnd > span[0]) {
                                issues.add("轨道 $trackId 内条目时间重叠：$itemId")
                                break
                            }
                        }
                        spans.add(intArrayOf(newStart, newEnd))
                    }
                    val linkedSource = item.objVal("source")
                    linkedItems[itemId] = LinkedGroupSupport.ItemInfo(
                        id = itemId,
                        kind = kind,
                        trackId = trackId,
                        trackType = type,
                        assetId = if (kind == "clip") linkedSource?.strVal("asset_id") ?: "" else "",
                        inMs = linkedSource?.intVal("in_ms") ?: 0,
                        outMs = linkedSource?.intVal("out_ms") ?: 0,
                        linkedGroupId = linkedGroupIdValue,
                    )
                }
            }
            issues.addAll(
                TransitionSupport.validateList(
                    sequence["transitions"],
                    transitionTrackTypes,
                    transitionItems,
                ),
            )
            val markerIds = HashSet<String>()
            when (val markersElement = sequence["markers"]) {
                null, is JsonNull -> Unit
                !is JsonArray -> issues.add("sequence.markers 必须是数组")
                else -> for (markerElement in markersElement) {
                    val marker = markerElement as? JsonObject
                    if (marker == null) {
                        issues.add("sequence.markers 含非对象项")
                        continue
                    }
                    val markerId = marker.strVal("id") ?: ""
                    if (!MARKER_ID_PATTERN.matches(markerId)) issues.add("marker id 非法：$markerId")
                    if (!markerIds.add(markerId)) issues.add("marker id 重复：$markerId")
                    val markerTime = marker.intVal("time_ms")
                    if (markerTime == null || markerTime < 0) issues.add("标记时间非法：$markerId")
                    val markerName = marker.strVal("name")
                    if (markerName == null || markerName.isBlank() || markerName.length > 80) {
                        issues.add("标记 name 必须为 1–80 个字符：$markerId")
                    }
                    val colorElement = marker["color"]
                    if (colorElement != null && colorElement !is JsonNull) {
                        val color = marker.strVal("color")
                        if (color == null || color !in MARKER_COLORS) {
                            issues.add("标记 color 非法：$markerId -> ${color ?: colorElement}")
                        }
                    }
                    val noteElement = marker["note"]
                    if (noteElement != null && noteElement !is JsonNull && marker.strVal("note") == null) {
                        issues.add("标记 note 必须为字符串或 null：$markerId")
                    }
                    val itemRefElement = marker["item_id"]
                    if (itemRefElement != null && itemRefElement !is JsonNull) {
                        val ref = marker.strVal("item_id")
                        if (ref == null || !ITEM_ID_PATTERN.matches(ref)) {
                            issues.add("标记 item_id 非法：$markerId")
                        }
                    }
                    if (marker.strVal("created_at").isNullOrBlank()) {
                        issues.add("标记缺少 created_at：$markerId")
                    }
                }
            }
            issues.addAll(LinkedGroupSupport.validate(sequence, linkedItems))
        }
        return issues
    }
}
