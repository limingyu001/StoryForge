package com.storyforge.lite.editing

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import java.security.MessageDigest
import java.time.Instant
import java.time.OffsetDateTime
import java.time.ZoneOffset
import java.time.format.DateTimeFormatter
import java.time.temporal.ChronoUnit
import kotlin.math.max

/**
 * Pure (Android-free, unit-testable) helpers for P17 versions, checkpoints, snapshot restore merges
 * and the recent-changes feed. The snapshot layout mirrors PC SnapshotStore:
 *   editing/snapshots/index.json
 *   editing/snapshots/versions/ver_<12hex>.json
 *   editing/snapshots/checkpoints/ckp_<12hex>.json
 */
object VersionSupport {
    const val INDEX_SCHEMA_VERSION = "1.0"
    const val CHECKPOINT_TTL_DAYS = 7L
    const val MAX_CHECKPOINTS_PER_SESSION = 20
    const val MAX_NAME_LENGTH = 120
    const val KIND_VERSION = "version"
    const val KIND_CHECKPOINT = "checkpoint"
    const val SOURCE_DRAFT = "draft"
    const val SOURCE_FORMAL = "formal"
    const val REASON_PRE_RESTORE = "pre_restore"

    val VERSION_ID_PATTERN = Regex("^ver_[a-f0-9]{12}$")
    val CHECKPOINT_ID_PATTERN = Regex("^ckp_[a-f0-9]{12}$")
    private val SNAPSHOT_PATH_PATTERN = Regex("^snapshots/(versions/(ver_[a-f0-9]{12})|checkpoints/(ckp_[a-f0-9]{12}))\\.json$")
    private val SHA256_PATTERN = Regex("^[a-f0-9]{64}$")
    private val EXPIRY_FORMAT = DateTimeFormatter.ofPattern("yyyy-MM-dd'T'HH:mm:ss.SSS'Z'").withZone(ZoneOffset.UTC)

    fun newVersionId(): String = EditingIds.random("ver_")
    fun newCheckpointId(): String = EditingIds.random("ckp_")
    fun newTransactionId(): String = EditingIds.transaction()

    fun normalizeName(raw: String?): String {
        val name = (raw ?: "").trim()
        if (name.isEmpty()) throw EditingException("EDITING_OP_INVALID", "名称不能为空")
        if (name.length > MAX_NAME_LENGTH) throw EditingException("EDITING_OP_INVALID", "名称不能超过 ${MAX_NAME_LENGTH} 个字符")
        return name
    }

    fun normalizeDescription(raw: String?): String? {
        val text = raw?.trim().orEmpty()
        return text.ifEmpty { null }
    }

    fun normalizeSessionId(raw: String?): String? {
        val text = raw?.trim().orEmpty()
        if (text.isEmpty()) return null
        if (text.length > 64) throw EditingException("EDITING_OP_INVALID", "会话编号不能超过 64 个字符")
        return text
    }

    fun nowIso(instant: Instant = Instant.now()): String =
        DateTimeFormatter.ISO_INSTANT.format(instant.truncatedTo(ChronoUnit.MILLIS))

    fun expiresAtIso(createdAt: Instant, days: Long = CHECKPOINT_TTL_DAYS): String =
        EXPIRY_FORMAT.format(createdAt.plusSeconds(days * 86400L))

    fun parseTime(value: String?): Instant? {
        if (value.isNullOrBlank()) return null
        return try {
            OffsetDateTime.parse(value.replace("Z", "+00:00")).toInstant()
        } catch (_: Exception) {
            null
        }
    }

    /** Compact deterministic JSON with sorted object keys (snapshot bytes are immutable and hashed). */
    fun canonicalJson(element: JsonElement): String = when (element) {
        is JsonObject -> element.entries
            .sortedBy { it.key }
            .joinToString(separator = ",", prefix = "{", postfix = "}") { (key, value) ->
                quote(key) + ":" + canonicalJson(value)
            }
        is JsonArray -> element.joinToString(separator = ",", prefix = "[", postfix = "]") { canonicalJson(it) }
        is JsonNull -> "null"
        is JsonPrimitive -> if (element.isString) quote(element.content) else element.content
    }

    private fun quote(text: String): String = buildString {
        append('"')
        for (ch in text) {
            when (ch) {
                '"' -> append("\\\"")
                '\\' -> append("\\\\")
                '\b' -> append("\\b")
                '\u000C' -> append("\\f")
                '\n' -> append("\\n")
                '\r' -> append("\\r")
                '\t' -> append("\\t")
                else -> if (ch.code < 0x20) {
                    append("\\u").append(ch.code.toString(16).padStart(4, '0'))
                } else {
                    append(ch)
                }
            }
        }
        append('"')
    }

    fun sha256Hex(bytes: ByteArray): String {
        val digest = MessageDigest.getInstance("SHA-256").digest(bytes)
        return buildString(digest.size * 2) {
            for (byte in digest) append((byte.toInt() and 0xff).toString(16).padStart(2, '0'))
        }
    }

    data class SnapshotIndex(
        val schemaVersion: String,
        val revision: Int,
        val versions: List<JsonObject>,
        val checkpoints: List<JsonObject>,
        val raw: JsonObject,
        val corrupt: Boolean = false,
        val warning: String? = null,
    )

    fun emptyIndex(): SnapshotIndex = SnapshotIndex(
        schemaVersion = INDEX_SCHEMA_VERSION,
        revision = 1,
        versions = emptyList(),
        checkpoints = emptyList(),
        raw = JsonObject(emptyMap()),
    )

    private fun corruptIndex(reason: String, raw: JsonObject = JsonObject(emptyMap())): SnapshotIndex =
        SnapshotIndex(
            schemaVersion = INDEX_SCHEMA_VERSION,
            revision = 1,
            versions = emptyList(),
            checkpoints = emptyList(),
            raw = raw,
            corrupt = true,
            warning = "快照索引损坏（$reason），已按空列表处理",
        )

    /** Validates and parses snapshots/index.json while preserving unknown fields on root and entries. */
    fun parseIndex(element: JsonElement?): SnapshotIndex {
        if (element == null) return emptyIndex()
        val obj = element as? JsonObject ?: return corruptIndex("根节点不是对象")
        val schema = obj.strVal("schema_version")
        if (schema != null && schema != INDEX_SCHEMA_VERSION) return corruptIndex("不支持的 schema_version：$schema")
        val revision = if (obj.containsKey("revision")) obj.intVal("revision") ?: return corruptIndex("revision 非法") else 1
        if (revision < 1) return corruptIndex("revision 非法")
        val versions = parseEntries(obj["versions"], KIND_VERSION) ?: return corruptIndex("versions 条目非法")
        val checkpoints = parseEntries(obj["checkpoints"], KIND_CHECKPOINT) ?: return corruptIndex("checkpoints 条目非法")
        return SnapshotIndex(
            schemaVersion = INDEX_SCHEMA_VERSION,
            revision = revision,
            versions = versions,
            checkpoints = checkpoints,
            raw = obj,
        )
    }

    private fun parseEntries(element: JsonElement?, kind: String): List<JsonObject>? {
        if (element == null) return emptyList()
        val array = element as? JsonArray ?: return null
        val result = ArrayList<JsonObject>(array.size)
        for (raw in array) {
            val entry = raw as? JsonObject ?: return null
            if (!isValidEntry(entry, kind)) return null
            result.add(entry)
        }
        return result
    }

    fun isValidEntry(entry: JsonObject, kind: String): Boolean {
        val id = entry.strVal("id") ?: return false
        val pattern = if (kind == KIND_VERSION) VERSION_ID_PATTERN else CHECKPOINT_ID_PATTERN
        if (!pattern.matches(id)) return false
        if (entry.strVal("name").isNullOrBlank()) return false
        if ((entry.intVal("revision") ?: 0) < 1) return false
        if (entry.strVal("created_at").isNullOrBlank()) return false
        val sha = entry.strVal("sha256") ?: return false
        if (!SHA256_PATTERN.matches(sha)) return false
        val path = entry.strVal("snapshot_path") ?: return false
        val match = SNAPSHOT_PATH_PATTERN.matchEntire(path) ?: return false
        val versionId = match.groupValues[2]
        val checkpointId = match.groupValues[3]
        return if (kind == KIND_VERSION) versionId == id && checkpointId.isEmpty()
        else checkpointId == id && versionId.isEmpty()
    }

    fun encodeIndex(index: SnapshotIndex): JsonObject {
        val base = if (index.corrupt) JsonObject(emptyMap()) else index.raw
        return base.withKeys(
            mapOf(
                "schema_version" to JsonPrimitive(INDEX_SCHEMA_VERSION),
                "revision" to JsonPrimitive(max(1, index.revision)),
                "versions" to JsonArray(index.versions),
                "checkpoints" to JsonArray(index.checkpoints),
            ),
        )
    }

    fun entryId(entry: JsonObject): String = entry.strVal("id") ?: ""
    fun entryName(entry: JsonObject): String = entry.strVal("name") ?: ""

    fun isCheckpointLive(entry: JsonObject, now: Instant): Boolean {
        val expires = parseTime(entry.strVal("expires_at")) ?: return true
        return expires.isAfter(now)
    }

    /** Drops expired checkpoints and keeps at most 20 live checkpoints per session (newest kept). */
    fun pruneCheckpoints(entries: List<JsonObject>, now: Instant): List<JsonObject> {
        val kept = ArrayList<JsonObject>()
        val perSession = HashMap<String, Int>()
        for (entry in entries.asReversed()) {
            if (!isCheckpointLive(entry, now)) continue
            val session = entry.strVal("session_id")?.takeIf { it.isNotBlank() } ?: "default"
            val count = (perSession[session] ?: 0) + 1
            if (count > MAX_CHECKPOINTS_PER_SESSION) continue
            perSession[session] = count
            kept.add(entry)
        }
        return kept.asReversed()
    }

    fun buildEntry(
        id: String,
        name: String,
        description: String?,
        revision: Int,
        snapshotPath: String,
        sha256: String,
        createdBy: String,
        createdAt: String,
        sessionId: String? = null,
        expiresAt: String? = null,
        source: String? = null,
        sourceDraftId: String? = null,
        reason: String? = null,
    ): JsonObject = buildJsonObject {
        put("id", id)
        put("name", name)
        put("description", description?.let { JsonPrimitive(it) } ?: JsonNull)
        put("revision", max(1, revision))
        put("snapshot_path", snapshotPath)
        put("sha256", sha256)
        put("created_by", createdBy)
        put("created_at", createdAt)
        put("session_id", sessionId?.let { JsonPrimitive(it) } ?: JsonNull)
        put("expires_at", expiresAt?.let { JsonPrimitive(it) } ?: JsonNull)
        if (source != null) put("source", source)
        if (sourceDraftId != null) put("source_draft_id", sourceDraftId)
        if (reason != null) put("reason", reason)
    }

    /**
     * Applies a snapshot as a new revision on top of the current document (PC restore semantics):
     * revisions are monotonic, current identity meta is preserved, and the director extension binding
     * is kept alive instead of being silently orphaned.
     */
    fun mergeRestored(
        current: JsonObject?,
        snapshot: JsonObject,
        now: String,
        actor: String = "system",
        transactionId: String = newTransactionId(),
    ): JsonObject {
        var restored = snapshot
        val snapMeta = restored.objVal("meta") ?: JsonObject(emptyMap())
        val currentMeta = current?.objVal("meta")
        val baseRevision = max(1, (currentMeta?.intVal("revision") ?: snapMeta.intVal("revision")) ?: 1)
        val newRevision = baseRevision + 1
        var newMeta = snapMeta
        if (currentMeta != null) {
            newMeta = newMeta.withKeys(
                mapOf(
                    "name" to (currentMeta["name"] ?: snapMeta["name"] ?: JsonPrimitive("")),
                    "description" to (currentMeta["description"] ?: JsonNull),
                    "status" to (currentMeta["status"] ?: snapMeta["status"] ?: JsonPrimitive("draft")),
                    "created_at" to (currentMeta["created_at"] ?: snapMeta["created_at"] ?: JsonPrimitive(now)),
                    "created_by" to (currentMeta["created_by"] ?: snapMeta["created_by"] ?: JsonNull),
                    "app_version" to (currentMeta["app_version"] ?: snapMeta["app_version"] ?: JsonNull),
                ),
            )
        }
        newMeta = newMeta.withKeys(
            mapOf(
                "revision" to JsonPrimitive(newRevision),
                "updated_at" to JsonPrimitive(now),
                "last_write" to buildJsonObject {
                    put("revision", newRevision)
                    put("transaction_id", transactionId)
                    put("idempotency_key", JsonNull)
                    put("actor", actor)
                    put("result", buildJsonObject { put("operation", "restore") })
                },
            ),
        )
        restored = restored.withKey("meta", newMeta)

        restored.objVal("assets")?.let { assets ->
            val snapRev = max(1, assets.intVal("revision") ?: 1)
            val currentRev = current?.objVal("assets")?.intVal("revision")?.let { max(1, it) }
            val nextRev = if (currentRev != null) max(currentRev + 1, snapRev + 1) else snapRev + 1
            restored = restored.withKey("assets", assets.withInt("revision", nextRev))
        }
        restored = bumpCollectionRevisions(restored, "sequences", current, now)
        restored = bumpCollectionRevisions(restored, "storyboards", current, now)
        restored = bumpCollectionRevisions(restored, "transcripts", current, now)
        restored = mergeDirectorBinding(current, restored)
        return restored
    }

    private fun bumpCollectionRevisions(doc: JsonObject, key: String, current: JsonObject?, now: String): JsonObject {
        val array = doc[key] as? JsonArray ?: return doc
        val currentById = HashMap<String, JsonObject>()
        (current?.get(key) as? JsonArray)?.forEach { element ->
            val item = element as? JsonObject ?: return@forEach
            val id = item.strVal("id") ?: return@forEach
            currentById[id] = item
        }
        val next = array.map { element ->
            val item = element as? JsonObject ?: return@map element
            val id = item.strVal("id")
            val existing = if (id != null) currentById[id] else null
            val snapRev = max(1, item.intVal("revision") ?: 1)
            val nextRev = if (existing != null) max(1, existing.intVal("revision") ?: 1) + 1 else snapRev + 1
            item.withKeys(
                mapOf(
                    "revision" to JsonPrimitive(nextRev),
                    "updated_at" to JsonPrimitive(now),
                ),
            )
        }
        return doc.withKey(key, JsonArray(next))
    }

    private fun mergeDirectorBinding(current: JsonObject?, restored: JsonObject): JsonObject {
        val currentBinding = current?.objVal("extensions")?.objVal("director") ?: return restored
        val restoredExtensions = restored.objVal("extensions") ?: JsonObject(emptyMap())
        val restoredBinding = restoredExtensions.objVal("director")
        if (restoredBinding == null) {
            var preserved = currentBinding.withKey("needs_reconcile", JsonPrimitive(true))
            preserved = preserved.withKey("applied_detail_instruction_ids", JsonArray(emptyList()))
            preserved = JsonObject(preserved.filterKeys { it != "applied_detail_instructions" })
            preserved.objVal("shot_map")?.let { shotMap ->
                preserved = preserved.withKey("shot_map", pruneBindingShotMap(shotMap, restored))
            }
            return restored.withKey("extensions", restoredExtensions.withKey("director", preserved))
        }
        var merged = JsonObject(currentBinding + restoredBinding)
        for (key in listOf("session_id", "plan_job_id", "first_cut_at")) {
            val value = merged[key]
            val missing = value == null || value is JsonNull || (value is JsonPrimitive && value.isString && value.content.isBlank())
            if (missing) currentBinding[key]?.let { merged = merged.withKey(key, it) }
        }
        val applied = (restoredBinding["applied_detail_instruction_ids"] as? JsonArray)
            ?: (restoredBinding["applied_detail_instructions"] as? JsonArray)
            ?: JsonArray(emptyList())
        merged = merged.withKey("applied_detail_instruction_ids", JsonArray(applied.toList()))
        merged.objVal("shot_map")?.let { shotMap ->
            val pruned = pruneBindingShotMap(shotMap, restored)
            merged = merged.withKey("shot_map", pruned)
            val currentShotMap = currentBinding.objVal("shot_map")
            if (currentShotMap != null && currentShotMap.isNotEmpty() && pruned.isEmpty()) {
                merged = merged.withKey("needs_reconcile", JsonPrimitive(true))
            }
        }
        return restored.withKey("extensions", restoredExtensions.withKey("director", merged))
    }

    private fun pruneBindingShotMap(shotMap: JsonObject, restored: JsonObject): JsonObject {
        val existingIds = HashSet<String>()
        (restored["sequences"] as? JsonArray)?.forEach { seqEl ->
            val seq = seqEl as? JsonObject ?: return@forEach
            (seq["tracks"] as? JsonArray)?.forEach { trackEl ->
                val track = trackEl as? JsonObject ?: return@forEach
                (track["items"] as? JsonArray)?.forEach { itemEl ->
                    (itemEl as? JsonObject)?.strVal("id")?.let { existingIds.add(it) }
                }
            }
        }
        val fields = listOf("clip_item_ids", "text_item_ids", "item_ids")
        val pruned = LinkedHashMap<String, JsonElement>()
        var anyBound = false
        for ((shotKey, raw) in shotMap) {
            val entry = (raw as? JsonObject)?.let { JsonObject(it) } ?: continue
            var next = entry
            var hasIds = false
            for (field in fields) {
                val ids = (entry[field] as? JsonArray) ?: continue
                val filtered = ids.filter { el ->
                    val id = (el as? JsonPrimitive)?.takeIf { it.isString }?.content
                    id != null && id in existingIds
                }
                if (filtered.isNotEmpty()) hasIds = true
                next = next.withKey(field, JsonArray(filtered))
            }
            if (!hasIds) next = next.withKey("status", JsonPrimitive("missing"))
            if (hasIds) anyBound = true
            pruned[shotKey] = next
        }
        if (pruned.isNotEmpty() && !anyBound) return JsonObject(emptyMap())
        return JsonObject(pruned)
    }
}
