package com.storyforge.lite

import com.storyforge.lite.data.ProjectRecord
import com.storyforge.lite.editing.AssetSyncInfo
import com.storyforge.lite.editing.ChangeLog
import com.storyforge.lite.editing.EditingDocuments
import com.storyforge.lite.editing.EditingException
import com.storyforge.lite.editing.SnapshotCorruptException
import com.storyforge.lite.editing.SnapshotStore
import com.storyforge.lite.editing.VersionSupport
import com.storyforge.lite.editing.arrVal
import com.storyforge.lite.editing.intVal
import com.storyforge.lite.editing.objVal
import com.storyforge.lite.editing.strVal
import com.storyforge.lite.editing.withKey
import com.storyforge.lite.editing.withKeys
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test
import java.io.File
import java.nio.file.Files
import java.time.Instant
import java.util.concurrent.Callable
import java.util.concurrent.Executors

class VersionSupportTest {
    private val baseNow = "2026-12-29T10:00:00.123Z"
    private val nowInstant: Instant = Instant.parse(baseNow)
    private val projectId = "project_aaaaaaaaaaaa"
    private val project = ProjectRecord(projectId, "版本测试", "uploaded", "portrait", null, baseNow, baseNow)
    private val videoInfo = AssetSyncInfo(
        mediaId = "media_bbbbbbbbbbbb",
        fileName = "demo.mp4",
        fileType = "video",
        fileSize = 1024,
        relativePath = "source/demo.mp4",
        sha256 = "abc",
        durationMs = 20000,
        analysisStatus = "ready",
        analysisRunId = "run_cccccccccccc",
    )
    private val testJson = Json { ignoreUnknownKeys = true }
    private val shaPattern = Regex("^[a-f0-9]{64}$")
    private val versionId = "ver_0123456789ab"
    private val checkpointId = "ckp_0123456789ab"
    private val versionSha = "a".repeat(64)
    private val checkpointSha = "b".repeat(64)
    private val tempDirs = ArrayList<File>()

    @After
    fun cleanupTempDirs() {
        tempDirs.forEach { runCatching { it.deleteRecursively() } }
        tempDirs.clear()
    }

    private fun newTempDir(): File {
        val dir = Files.createTempDirectory("sf-version-support-test-").toFile()
        tempDirs.add(dir)
        return dir
    }

    private fun expectEditingError(code: String, block: () -> Unit) {
        try {
            block()
            fail("expected EditingException $code")
        } catch (error: EditingException) {
            assertEquals(code, error.code)
        }
    }

    private fun expectSnapshotCorrupt(block: () -> Unit): SnapshotCorruptException {
        try {
            block()
        } catch (error: SnapshotCorruptException) {
            return error
        }
        fail("expected SnapshotCorruptException")
        throw AssertionError("expected SnapshotCorruptException")
    }

    private fun initialDoc(): JsonObject =
        EditingDocuments.initialDocument(project, listOf(videoInfo), baseNow, "test")

    private fun readIndexFile(store: SnapshotStore): JsonObject =
        testJson.parseToJsonElement(store.indexFile.readText(Charsets.UTF_8)) as JsonObject

    private fun snapshotEntry(
        kind: String,
        id: String,
        sha: String = if (kind == VersionSupport.KIND_VERSION) versionSha else checkpointSha,
        snapshotPath: String = if (kind == VersionSupport.KIND_VERSION) "snapshots/versions/$id.json" else "snapshots/checkpoints/$id.json",
        name: String = "条目",
        revision: Int = 1,
        createdAt: String = baseNow,
        sessionId: String? = null,
        expiresAt: String? = null,
        extra: Map<String, JsonElement> = emptyMap(),
    ): JsonObject = buildJsonObject {
        put("id", id)
        put("name", name)
        put("description", JsonNull)
        put("revision", revision)
        put("snapshot_path", snapshotPath)
        put("sha256", sha)
        put("created_by", "user")
        put("created_at", createdAt)
        put("session_id", sessionId?.let { JsonPrimitive(it) } ?: JsonNull)
        put("expires_at", expiresAt?.let { JsonPrimitive(it) } ?: JsonNull)
        for ((key, value) in extra) put(key, value)
    }

    private fun indexJson(
        versions: JsonElement = JsonArray(emptyList<JsonElement>()),
        checkpoints: JsonElement = JsonArray(emptyList<JsonElement>()),
        revision: JsonElement = JsonPrimitive(1),
        schemaVersion: String? = VersionSupport.INDEX_SCHEMA_VERSION,
    ): JsonObject = buildJsonObject {
        schemaVersion?.let { put("schema_version", it) }
        put("revision", revision)
        put("versions", versions)
        put("checkpoints", checkpoints)
    }

    private fun entriesArray(vararg entries: JsonElement): JsonArray = JsonArray(entries.toList())

    private fun checkpoint(id: String, sessionId: String?, expiresAt: String?): JsonObject = buildJsonObject {
        put("id", id)
        put("session_id", sessionId?.let { JsonPrimitive(it) } ?: JsonNull)
        put("expires_at", expiresAt?.let { JsonPrimitive(it) } ?: JsonNull)
    }

    private fun checkpointIdAt(index: Int): String = "ckp_" + index.toString(16).padStart(12, '0')

    private fun sequence(id: String, revision: Int, vararg itemIds: String): JsonObject = buildJsonObject {
        put("id", id)
        put("name", "序列")
        put("revision", revision)
        put("tracks", buildJsonArray {
            add(buildJsonObject {
                put("id", "trk_0123456789ab")
                put("type", "video")
                put("name", "V1")
                put("index", 0)
                put("items", buildJsonArray {
                    for (itemId in itemIds) {
                        add(buildJsonObject {
                            put("id", itemId)
                            put("kind", "clip")
                            put("timeline_start_ms", 0)
                            put("duration_ms", 1000)
                        })
                    }
                })
            })
        })
    }

    private fun revisedObject(id: String, revision: Int): JsonObject = buildJsonObject {
        put("id", id)
        put("revision", revision)
    }

    private fun JsonObject.stringList(key: String): List<String> =
        (this[key] as? JsonArray)?.mapNotNull { element ->
            val primitive = element as? JsonPrimitive
            if (primitive != null && primitive.isString) primitive.content else null
        } ?: emptyList()

    // --- VersionSupport -----------------------------------------------------

    @Test
    fun normalizeNameAndDescription() {
        assertEquals("版本一", VersionSupport.normalizeName("  版本一  "))
        assertEquals("a".repeat(120), VersionSupport.normalizeName(" " + "a".repeat(120) + " "))
        expectEditingError("EDITING_OP_INVALID") { VersionSupport.normalizeName(null) }
        expectEditingError("EDITING_OP_INVALID") { VersionSupport.normalizeName("") }
        expectEditingError("EDITING_OP_INVALID") { VersionSupport.normalizeName("   ") }
        expectEditingError("EDITING_OP_INVALID") { VersionSupport.normalizeName("a".repeat(121)) }
        assertNull(VersionSupport.normalizeDescription(null))
        assertNull(VersionSupport.normalizeDescription(""))
        assertNull(VersionSupport.normalizeDescription("   "))
        assertEquals("说明", VersionSupport.normalizeDescription("  说明  "))
    }

    @Test
    fun canonicalJsonSortsKeysEscapesStringsAndKeepsUtf8() {
        val obj = buildJsonObject {
            put("b", "line1\nline2\t\"q\"\\slash")
            put("a", 1)
            put("中文", "中文值")
            put("ctrl", "\u0001\b\u000C\r")
            put("nested", buildJsonObject {
                put("z", true)
                put("y", JsonNull)
            })
            put("arr", buildJsonArray {
                add(JsonPrimitive("x"))
                add(JsonPrimitive(2))
                add(JsonNull)
            })
        }
        val expected = """{"a":1,"arr":["x",2,null],"b":"line1\nline2\t\"q\"\\slash","ctrl":"\u0001\b\f\r","nested":{"y":null,"z":true},"中文":"中文值"}"""
        assertEquals(expected, VersionSupport.canonicalJson(obj))
        assertEquals("5", VersionSupport.canonicalJson(JsonPrimitive(5)))
        assertEquals("true", VersionSupport.canonicalJson(JsonPrimitive(true)))
        assertEquals("null", VersionSupport.canonicalJson(JsonNull))
    }

    @Test
    fun sha256HexMatchesKnownVectors() {
        assertEquals(
            "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad",
            VersionSupport.sha256Hex("abc".toByteArray(Charsets.UTF_8)),
        )
        assertEquals(
            "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
            VersionSupport.sha256Hex(ByteArray(0)),
        )
        assertTrue(shaPattern.matches(VersionSupport.sha256Hex("中文".toByteArray(Charsets.UTF_8))))
    }

    @Test
    fun timeHelpersParseAndFormat() {
        assertEquals(baseNow, VersionSupport.nowIso(nowInstant))
        assertEquals("2027-01-05T10:00:00.123Z", VersionSupport.expiresAtIso(nowInstant))
        val zero = Instant.parse("2026-12-29T10:00:00Z")
        assertEquals("2027-01-05T10:00:00.000Z", VersionSupport.expiresAtIso(zero))
        assertEquals("2027-01-06T10:00:00.000Z", VersionSupport.expiresAtIso(zero, 8))
        assertEquals(nowInstant.plusSeconds(7 * 86400), VersionSupport.parseTime("2027-01-05T10:00:00.123Z"))
        assertEquals(nowInstant, VersionSupport.parseTime("2026-12-29T18:00:00.123+08:00"))
        assertEquals(nowInstant, VersionSupport.parseTime(VersionSupport.nowIso(nowInstant)))
        assertNull(VersionSupport.parseTime(null))
        assertNull(VersionSupport.parseTime(""))
        assertNull(VersionSupport.parseTime("   "))
        assertNull(VersionSupport.parseTime("not-a-time"))
        assertNull(VersionSupport.parseTime("2026-12-29"))
    }

    @Test
    fun pruneCheckpointsDropsExpiredAndKeepsNewest20PerSession() {
        val liveExpiry = VersionSupport.expiresAtIso(nowInstant, 1)
        val expiredExpiry = VersionSupport.expiresAtIso(nowInstant.minusSeconds(8 * 86400))
        val entries = listOf(
            checkpoint(checkpointIdAt(0), "dsn_aaaaaaaaaaaa", liveExpiry),
            checkpoint(checkpointIdAt(1), "dsn_aaaaaaaaaaaa", expiredExpiry),
            checkpoint(checkpointIdAt(2), "dsn_aaaaaaaaaaaa", "2026-12-29T10:00:00.000Z"),
            checkpoint(checkpointIdAt(3), "dsn_aaaaaaaaaaaa", null),
            checkpoint(checkpointIdAt(4), "dsn_aaaaaaaaaaaa", "  "),
        )
        val pruned = VersionSupport.pruneCheckpoints(entries, nowInstant)
        assertEquals(
            listOf(checkpointIdAt(0), checkpointIdAt(3), checkpointIdAt(4)),
            pruned.map { VersionSupport.entryId(it) },
        )

        val sessionA = (0 until 25).map { checkpoint(checkpointIdAt(it), "dsn_a", liveExpiry) }
        val sessionB = (0 until 3).map { checkpoint(checkpointIdAt(100 + it), "dsn_b", liveExpiry) }
        val capped = VersionSupport.pruneCheckpoints(sessionA + sessionB, nowInstant)
        val cappedIds = capped.map { VersionSupport.entryId(it) }
        assertEquals(23, cappedIds.size)
        assertEquals(
            sessionA.drop(5).map { VersionSupport.entryId(it) } + sessionB.map { VersionSupport.entryId(it) },
            cappedIds,
        )

        val defaultSession = (0 until 21).map { checkpoint(checkpointIdAt(200 + it), null, liveExpiry) }
        val defaultPruned = VersionSupport.pruneCheckpoints(defaultSession, nowInstant)
        assertEquals(20, defaultPruned.size)
        assertEquals(defaultSession.drop(1).map { VersionSupport.entryId(it) }, defaultPruned.map { VersionSupport.entryId(it) })
    }

    @Test
    fun parseIndexPreservesUnknownFieldsAndRejectsInvalidEntries() {
        val validVersion = snapshotEntry(
            VersionSupport.KIND_VERSION,
            versionId,
            extra = mapOf("custom_entry" to JsonPrimitive("keep-entry"), "custom_number" to JsonPrimitive(7)),
        )
        val validCheckpoint = snapshotEntry(
            VersionSupport.KIND_CHECKPOINT,
            checkpointId,
            sessionId = "dsn_0123456789ab",
            expiresAt = "2027-01-05T00:00:00.000Z",
        )
        val root = buildJsonObject {
            put("schema_version", "1.0")
            put("revision", 4)
            put("versions", entriesArray(validVersion))
            put("checkpoints", entriesArray(validCheckpoint))
            put("root_extra", "keep-root")
        }
        val parsed = VersionSupport.parseIndex(root)
        assertFalse(parsed.corrupt)
        assertNull(parsed.warning)
        assertEquals("1.0", parsed.schemaVersion)
        assertEquals(4, parsed.revision)
        assertEquals(listOf(validVersion), parsed.versions)
        assertEquals(listOf(validCheckpoint), parsed.checkpoints)
        assertEquals("keep-entry", parsed.versions[0].strVal("custom_entry"))
        assertEquals(JsonPrimitive(7), parsed.versions[0]["custom_number"])
        val encoded = VersionSupport.encodeIndex(parsed)
        assertEquals(JsonPrimitive("keep-root"), encoded["root_extra"])
        assertEquals("1.0", encoded.strVal("schema_version"))
        assertEquals(4, encoded.intVal("revision"))
        val encodedVersion = encoded.arrVal("versions")!![0] as JsonObject
        assertEquals(JsonPrimitive("keep-entry"), encodedVersion["custom_entry"])

        val empty = VersionSupport.parseIndex(null)
        assertFalse(empty.corrupt)
        assertEquals(1, empty.revision)
        assertTrue(empty.versions.isEmpty())
        assertTrue(empty.checkpoints.isEmpty())
        assertTrue(empty.raw.isEmpty())
        val minimal = VersionSupport.parseIndex(buildJsonObject { put("versions", JsonArray(emptyList<JsonElement>())) })
        assertFalse(minimal.corrupt)
        assertEquals(1, minimal.revision)

        fun assertCorrupt(label: String, element: JsonElement) {
            val index = VersionSupport.parseIndex(element)
            assertTrue("$label should be corrupt", index.corrupt)
            assertNotNull("$label warning", index.warning)
            assertTrue("$label versions empty", index.versions.isEmpty())
            assertTrue("$label checkpoints empty", index.checkpoints.isEmpty())
        }

        assertCorrupt("root not object", JsonPrimitive("x"))
        assertCorrupt("unsupported schema", indexJson(schemaVersion = "2.0"))
        assertCorrupt("non numeric revision", indexJson(revision = JsonPrimitive("abc")))
        assertCorrupt("zero revision", indexJson(revision = JsonPrimitive(0)))
        assertCorrupt("versions not array", indexJson(versions = JsonPrimitive("nope")))
        assertCorrupt("checkpoints not array", indexJson(checkpoints = JsonPrimitive("nope")))
        assertCorrupt(
            "version id/path mismatch",
            indexJson(versions = entriesArray(snapshotEntry(VersionSupport.KIND_VERSION, versionId, snapshotPath = "snapshots/versions/ver_ffffffffffff.json"))),
        )
        assertCorrupt(
            "version path uses checkpoint dir",
            indexJson(versions = entriesArray(snapshotEntry(VersionSupport.KIND_VERSION, versionId, snapshotPath = "snapshots/checkpoints/$checkpointId.json"))),
        )
        assertCorrupt(
            "version entry non-object",
            indexJson(versions = entriesArray(JsonPrimitive("bad"))),
        )
        assertCorrupt(
            "version invalid sha text",
            indexJson(versions = entriesArray(snapshotEntry(VersionSupport.KIND_VERSION, versionId, sha = "xyz"))),
        )
        assertCorrupt(
            "version uppercase sha",
            indexJson(versions = entriesArray(snapshotEntry(VersionSupport.KIND_VERSION, versionId, sha = "A".repeat(64)))),
        )
        assertCorrupt(
            "version short sha",
            indexJson(versions = entriesArray(snapshotEntry(VersionSupport.KIND_VERSION, versionId, sha = "a".repeat(63)))),
        )
        assertCorrupt(
            "version bad id",
            indexJson(versions = entriesArray(snapshotEntry(VersionSupport.KIND_VERSION, "ver_XYZ"))),
        )
        assertCorrupt(
            "version blank name",
            indexJson(versions = entriesArray(snapshotEntry(VersionSupport.KIND_VERSION, versionId, name = "   "))),
        )
        assertCorrupt(
            "version zero revision",
            indexJson(versions = entriesArray(snapshotEntry(VersionSupport.KIND_VERSION, versionId, revision = 0))),
        )
        assertCorrupt(
            "version blank created_at",
            indexJson(versions = entriesArray(snapshotEntry(VersionSupport.KIND_VERSION, versionId, createdAt = " "))),
        )
        assertCorrupt(
            "version traversal path",
            indexJson(versions = entriesArray(snapshotEntry(VersionSupport.KIND_VERSION, versionId, snapshotPath = "snapshots/versions/../$versionId.json"))),
        )
        assertCorrupt(
            "checkpoint in versions",
            indexJson(versions = entriesArray(snapshotEntry(VersionSupport.KIND_CHECKPOINT, checkpointId))),
        )
        assertCorrupt(
            "checkpoint id/path mismatch",
            indexJson(checkpoints = entriesArray(snapshotEntry(VersionSupport.KIND_CHECKPOINT, checkpointId, snapshotPath = "snapshots/checkpoints/ckp_ffffffffffff.json"))),
        )
        assertCorrupt(
            "version in checkpoints",
            indexJson(checkpoints = entriesArray(snapshotEntry(VersionSupport.KIND_VERSION, versionId))),
        )
        assertCorrupt(
            "entry missing created_at",
            indexJson(versions = entriesArray(JsonObject(snapshotEntry(VersionSupport.KIND_VERSION, versionId) - "created_at"))),
        )
    }

    @Test
    fun mergeRestoredBumpsRevisionsAndPreservesCurrentIdentity() {
        val current = buildJsonObject {
            put("meta", buildJsonObject {
                put("name", "当前名称")
                put("description", "当前描述")
                put("status", "active")
                put("revision", 5)
                put("created_at", "2026-01-01T00:00:00.000Z")
                put("updated_at", "2026-12-20T00:00:00.000Z")
                put("created_by", "alice")
                put("app_version", "1.0.0")
            })
            put("assets", buildJsonObject {
                put("revision", 4)
                put("items", JsonArray(emptyList<JsonElement>()))
            })
            put("sequences", buildJsonArray {
                add(sequence("seq_0123456789ab", 8, "itm_0123456789ab"))
            })
            put("storyboards", buildJsonArray { add(revisedObject("sbd_0123456789ab", 3)) })
            put("transcripts", buildJsonArray { add(revisedObject("trs_0123456789ab", 7)) })
            put("custom_top", "current-top")
        }
        val snapshot = buildJsonObject {
            put("meta", buildJsonObject {
                put("name", "快照名称")
                put("description", "快照描述")
                put("status", "draft")
                put("revision", 2)
                put("created_at", "2025-01-01T00:00:00.000Z")
                put("updated_at", "2025-12-01T00:00:00.000Z")
                put("created_by", "bob")
                put("app_version", "0.1.0")
                put("snap_meta_extra", "keep-snap-meta")
            })
            put("assets", buildJsonObject {
                put("revision", 1)
                put("items", JsonArray(emptyList<JsonElement>()))
            })
            put("sequences", buildJsonArray {
                add(sequence("seq_0123456789ab", 1, "itm_0123456789ab"))
                add(sequence("seq_aaaaaaaaaaaa", 2, "itm_bbbbbbbbbbbb"))
            })
            put("storyboards", buildJsonArray {
                add(revisedObject("sbd_0123456789ab", 1))
                add(revisedObject("sbd_bbbbbbbbbbbb", 1))
            })
            put("transcripts", buildJsonArray { add(revisedObject("trs_0123456789ab", 1)) })
            put("custom_top", "snap-top")
            put("snap_only_top", "keep-snap-top")
        }
        val restoreNow = "2026-12-30T00:00:00.000Z"
        val merged = VersionSupport.mergeRestored(
            current,
            snapshot,
            restoreNow,
            actor = "restorer",
            transactionId = "txn_0123456789ab",
        )
        val meta = merged.objVal("meta")!!
        assertEquals(6, meta.intVal("revision"))
        assertEquals(restoreNow, meta.strVal("updated_at"))
        assertEquals("当前名称", meta.strVal("name"))
        assertEquals("当前描述", meta.strVal("description"))
        assertEquals("active", meta.strVal("status"))
        assertEquals("2026-01-01T00:00:00.000Z", meta.strVal("created_at"))
        assertEquals("alice", meta.strVal("created_by"))
        assertEquals("1.0.0", meta.strVal("app_version"))
        assertEquals("keep-snap-meta", meta.strVal("snap_meta_extra"))
        val lastWrite = meta.objVal("last_write")!!
        assertEquals(6, lastWrite.intVal("revision"))
        assertEquals("txn_0123456789ab", lastWrite.strVal("transaction_id"))
        assertEquals(JsonNull, lastWrite["idempotency_key"])
        assertEquals("restorer", lastWrite.strVal("actor"))
        assertEquals("restore", lastWrite.objVal("result")?.strVal("operation"))

        assertEquals(5, merged.objVal("assets")?.intVal("revision"))

        val sequences = merged.arrVal("sequences")!!
        assertEquals(2, sequences.size)
        val seq0 = sequences[0] as JsonObject
        assertEquals("seq_0123456789ab", seq0.strVal("id"))
        assertEquals(9, seq0.intVal("revision"))
        assertEquals(restoreNow, seq0.strVal("updated_at"))
        val seq0Items = (seq0.arrVal("tracks")!![0] as JsonObject).arrVal("items")!!
        assertEquals("itm_0123456789ab", (seq0Items[0] as JsonObject).strVal("id"))
        val seq1 = sequences[1] as JsonObject
        assertEquals("seq_aaaaaaaaaaaa", seq1.strVal("id"))
        assertEquals(3, seq1.intVal("revision"))
        assertEquals(restoreNow, seq1.strVal("updated_at"))

        val boards = merged.arrVal("storyboards")!!
        assertEquals(2, boards.size)
        assertEquals(4, (boards[0] as JsonObject).intVal("revision"))
        assertEquals(restoreNow, (boards[0] as JsonObject).strVal("updated_at"))
        assertEquals(2, (boards[1] as JsonObject).intVal("revision"))
        assertEquals(restoreNow, (boards[1] as JsonObject).strVal("updated_at"))

        val transcripts = merged.arrVal("transcripts")!!
        assertEquals(1, transcripts.size)
        assertEquals(8, (transcripts[0] as JsonObject).intVal("revision"))
        assertEquals(restoreNow, (transcripts[0] as JsonObject).strVal("updated_at"))

        assertEquals("snap-top", merged.strVal("custom_top"))
        assertEquals("keep-snap-top", merged.strVal("snap_only_top"))
    }

    @Test
    fun mergeRestoredWithoutCurrentUsesSnapshotAsBase() {
        val snapshot = buildJsonObject {
            put("meta", buildJsonObject {
                put("name", "快照名")
                put("revision", 3)
            })
            put("assets", buildJsonObject { put("revision", 2) })
            put("sequences", buildJsonArray { add(sequence("seq_0123456789ab", 1, "itm_0123456789ab")) })
            put("extensions", buildJsonObject {
                put("director", buildJsonObject { put("session_id", "dsn_snap00000000") })
            })
        }
        val restoreNow = "2026-12-30T00:00:00.000Z"
        val merged = VersionSupport.mergeRestored(
            null,
            snapshot,
            restoreNow,
            actor = "system",
            transactionId = "txn_aaaaaaaaaaaa",
        )
        val meta = merged.objVal("meta")!!
        assertEquals(4, meta.intVal("revision"))
        assertEquals("快照名", meta.strVal("name"))
        assertEquals(restoreNow, meta.strVal("updated_at"))
        val lastWrite = meta.objVal("last_write")!!
        assertEquals(4, lastWrite.intVal("revision"))
        assertEquals("system", lastWrite.strVal("actor"))
        assertEquals("txn_aaaaaaaaaaaa", lastWrite.strVal("transaction_id"))
        assertEquals("restore", lastWrite.objVal("result")?.strVal("operation"))
        assertEquals(3, merged.objVal("assets")?.intVal("revision"))
        val seq0 = merged.arrVal("sequences")!![0] as JsonObject
        assertEquals(2, seq0.intVal("revision"))
        assertEquals(restoreNow, seq0.strVal("updated_at"))
        val director = merged.objVal("extensions")?.objVal("director")!!
        assertEquals("dsn_snap00000000", director.strVal("session_id"))
        assertFalse(director.containsKey("needs_reconcile"))
    }

    @Test
    fun mergeRestoredPreservesCurrentDirectorBindingWhenSnapshotLacksIt() {
        val current = buildJsonObject {
            put("meta", buildJsonObject { put("revision", 2) })
            put("sequences", buildJsonArray { add(sequence("seq_0123456789ab", 2, "itm_0123456789ab")) })
            put("extensions", buildJsonObject {
                put("other_ext", "keep-other")
                put("director", buildJsonObject {
                    put("session_id", "dsn_111111111111")
                    put("plan_job_id", "job_old")
                    put("shot_map", buildJsonObject {
                        put("shot_1", buildJsonObject {
                            put("clip_item_ids", buildJsonArray {
                                add(JsonPrimitive("itm_0123456789ab"))
                                add(JsonPrimitive("itm_deadbeef0000"))
                            })
                            put("text_item_ids", buildJsonArray { })
                        })
                        put("shot_2", buildJsonObject {
                            put("item_ids", buildJsonArray { add(JsonPrimitive("itm_deadbeef0000")) })
                        })
                    })
                    put("applied_detail_instructions", buildJsonArray { add(JsonPrimitive("x")) })
                    put("applied_detail_instruction_ids", buildJsonArray { add(JsonPrimitive("old")) })
                    put("custom_binding", "keep-binding")
                })
            })
        }
        val snapshot = buildJsonObject {
            put("meta", buildJsonObject { put("revision", 1) })
            put("sequences", buildJsonArray { add(sequence("seq_0123456789ab", 1, "itm_0123456789ab")) })
            put("extensions", buildJsonObject { put("other_ext", "snap-other") })
        }
        val merged = VersionSupport.mergeRestored(current, snapshot, baseNow, actor = "system", transactionId = "txn_0123456789ab")
        val extensions = merged.objVal("extensions")!!
        assertEquals("snap-other", extensions.strVal("other_ext"))
        val director = extensions.objVal("director")!!
        assertEquals("dsn_111111111111", director.strVal("session_id"))
        assertEquals("job_old", director.strVal("plan_job_id"))
        assertEquals(JsonPrimitive(true), director["needs_reconcile"])
        assertTrue((director["applied_detail_instruction_ids"] as JsonArray).isEmpty())
        assertFalse(director.containsKey("applied_detail_instructions"))
        assertEquals("keep-binding", director.strVal("custom_binding"))
        val shotMap = director.objVal("shot_map")!!
        assertEquals(setOf("shot_1", "shot_2"), shotMap.keys)
        val shot1 = shotMap.objVal("shot_1")!!
        assertEquals(listOf("itm_0123456789ab"), shot1.stringList("clip_item_ids"))
        assertTrue(shot1.stringList("text_item_ids").isEmpty())
        assertFalse(shot1.containsKey("status"))
        val shot2 = shotMap.objVal("shot_2")!!
        assertTrue(shot2.stringList("item_ids").isEmpty())
        assertEquals("missing", shot2.strVal("status"))
    }

    @Test
    fun mergeRestoredPrunesShotMapMarksMissingAndClearsWhenAllUnbound() {
        val current = buildJsonObject {
            put("meta", buildJsonObject { put("revision", 1) })
            put("extensions", buildJsonObject {
                put("director", buildJsonObject {
                    put("session_id", "dsn_111111111111")
                    put("shot_map", buildJsonObject {
                        put("shot_1", buildJsonObject {
                            put("clip_item_ids", buildJsonArray { add(JsonPrimitive("itm_missing00000")) })
                            put("text_item_ids", buildJsonArray { add(JsonPrimitive("itm_missing11111")) })
                        })
                    })
                    put("applied_detail_instructions", buildJsonArray { add(JsonPrimitive("x")) })
                    put("applied_detail_instruction_ids", buildJsonArray { add(JsonPrimitive("x")) })
                })
            })
        }
        val snapshotWithSequence = buildJsonObject {
            put("meta", buildJsonObject { put("revision", 1) })
            put("sequences", buildJsonArray { add(sequence("seq_0123456789ab", 1, "itm_0123456789ab")) })
        }
        val merged = VersionSupport.mergeRestored(
            current,
            snapshotWithSequence,
            baseNow,
            actor = "system",
            transactionId = "txn_0123456789ab",
        )
        val director = merged.objVal("extensions")?.objVal("director")!!
        assertEquals(JsonPrimitive(true), director["needs_reconcile"])
        assertTrue(director.objVal("shot_map")!!.isEmpty())
        assertTrue((director["applied_detail_instruction_ids"] as JsonArray).isEmpty())
        assertFalse(director.containsKey("applied_detail_instructions"))

        val snapshotNoSequences = buildJsonObject { put("meta", buildJsonObject { put("revision", 1) }) }
        val mergedNoSeq = VersionSupport.mergeRestored(
            current,
            snapshotNoSequences,
            baseNow,
            actor = "system",
            transactionId = "txn_0123456789ab",
        )
        val directorNoSeq = mergedNoSeq.objVal("extensions")?.objVal("director")!!
        assertTrue(directorNoSeq.objVal("shot_map")!!.isEmpty())
        assertEquals(JsonPrimitive(true), directorNoSeq["needs_reconcile"])
    }

    @Test
    fun mergeRestoredMergesBothDirectorBindings() {
        val current = buildJsonObject {
            put("meta", buildJsonObject { put("revision", 1) })
            put("sequences", buildJsonArray { add(sequence("seq_0123456789ab", 1, "itm_0123456789ab")) })
            put("extensions", buildJsonObject {
                put("director", buildJsonObject {
                    put("session_id", "dsn_111111111111")
                    put("plan_job_id", "job_current")
                    put("first_cut_at", "2026-12-01T00:00:00.000Z")
                    put("applied_detail_instruction_ids", buildJsonArray { add(JsonPrimitive("old")) })
                    put("shot_map", buildJsonObject {
                        put("shot_1", buildJsonObject {
                            put("clip_item_ids", buildJsonArray {
                                add(JsonPrimitive("itm_0123456789ab"))
                                add(JsonPrimitive("itm_gone00000000"))
                            })
                        })
                    })
                    put("current_only", "keep-current")
                })
            })
        }
        val snapshot = buildJsonObject {
            put("meta", buildJsonObject { put("revision", 1) })
            put("sequences", buildJsonArray { add(sequence("seq_0123456789ab", 1, "itm_0123456789ab")) })
            put("extensions", buildJsonObject {
                put("director", buildJsonObject {
                    put("session_id", "")
                    put("plan_job_id", JsonNull)
                    put("applied_detail_instruction_ids", buildJsonArray {
                        add(JsonPrimitive("new1"))
                        add(JsonPrimitive("new2"))
                    })
                    put("shot_map", buildJsonObject {
                        put("shot_1", buildJsonObject {
                            put("clip_item_ids", buildJsonArray {
                                add(JsonPrimitive("itm_0123456789ab"))
                                add(JsonPrimitive("itm_gone00000000"))
                            })
                            put("text_item_ids", buildJsonArray { })
                        })
                    })
                    put("restored_only", "keep-restored")
                })
            })
        }
        val merged = VersionSupport.mergeRestored(
            current,
            snapshot,
            baseNow,
            actor = "system",
            transactionId = "txn_0123456789ab",
        )
        val director = merged.objVal("extensions")?.objVal("director")!!
        assertEquals("dsn_111111111111", director.strVal("session_id"))
        assertEquals("job_current", director.strVal("plan_job_id"))
        assertEquals("2026-12-01T00:00:00.000Z", director.strVal("first_cut_at"))
        assertEquals(listOf("new1", "new2"), director.stringList("applied_detail_instruction_ids"))
        assertFalse(director.containsKey("needs_reconcile"))
        assertEquals("keep-current", director.strVal("current_only"))
        assertEquals("keep-restored", director.strVal("restored_only"))
        val shot1 = director.objVal("shot_map")!!.objVal("shot_1")!!
        assertEquals(listOf("itm_0123456789ab"), shot1.stringList("clip_item_ids"))
        assertTrue(shot1.stringList("text_item_ids").isEmpty())
        assertFalse(shot1.containsKey("status"))

        val snapshotBindingWins = buildJsonObject {
            put("meta", buildJsonObject { put("revision", 1) })
            put("sequences", buildJsonArray { add(sequence("seq_0123456789ab", 1, "itm_0123456789ab")) })
            put("extensions", buildJsonObject {
                put("director", buildJsonObject {
                    put("session_id", "dsn_222222222222")
                    put("plan_job_id", "job_restored")
                    put("first_cut_at", "2026-12-02T00:00:00.000Z")
                    put("shot_map", buildJsonObject {
                        put("shot_x", buildJsonObject {
                            put("item_ids", buildJsonArray { add(JsonPrimitive("itm_gone00000000")) })
                        })
                    })
                })
            })
        }
        val merged2 = VersionSupport.mergeRestored(
            current,
            snapshotBindingWins,
            baseNow,
            actor = "system",
            transactionId = "txn_0123456789ab",
        )
        val director2 = merged2.objVal("extensions")?.objVal("director")!!
        assertEquals("dsn_222222222222", director2.strVal("session_id"))
        assertEquals("job_restored", director2.strVal("plan_job_id"))
        assertEquals("2026-12-02T00:00:00.000Z", director2.strVal("first_cut_at"))
        assertTrue(director2.objVal("shot_map")!!.isEmpty())
        assertEquals(JsonPrimitive(true), director2["needs_reconcile"])
        assertTrue((director2["applied_detail_instruction_ids"] as JsonArray).isEmpty())
    }

    // --- SnapshotStore ------------------------------------------------------

    @Test
    fun createVersionWritesIndexAndSnapshotWithMatchingSha() {
        val dir = newTempDir()
        val store = SnapshotStore(projectId, dir)
        val doc = initialDoc()
        assertTrue(EditingDocuments.validate(doc).isEmpty())
        val created = store.createVersion(
            doc,
            "  我的版本  ",
            "说明",
            VersionSupport.SOURCE_DRAFT,
            "drf_0123456789ab",
            createdBy = "tester",
            now = nowInstant,
        )
        assertEquals(2, created.indexRevision)
        val entry = created.entry
        val id = entry.strVal("id")!!
        assertTrue(VersionSupport.VERSION_ID_PATTERN.matches(id))
        assertEquals("我的版本", entry.strVal("name"))
        assertEquals("说明", entry.strVal("description"))
        assertEquals(1, entry.intVal("revision"))
        assertEquals("snapshots/versions/$id.json", entry.strVal("snapshot_path"))
        val sha = entry.strVal("sha256")!!
        assertTrue(shaPattern.matches(sha))
        assertEquals(VersionSupport.SOURCE_DRAFT, entry.strVal("source"))
        assertEquals("drf_0123456789ab", entry.strVal("source_draft_id"))
        assertEquals("tester", entry.strVal("created_by"))
        assertEquals(VersionSupport.nowIso(nowInstant), entry.strVal("created_at"))
        assertEquals(JsonNull, entry["session_id"])
        assertEquals(JsonNull, entry["expires_at"])
        assertFalse(entry.containsKey("reason"))

        val indexFile = File(dir, "snapshots/index.json")
        assertTrue(indexFile.isFile)
        val storedFile = File(dir, "snapshots/versions/$id.json")
        assertTrue(storedFile.isFile)
        val rawBytes = storedFile.readBytes()
        val canonicalText = VersionSupport.canonicalJson(doc) + "\n"
        assertEquals(canonicalText, rawBytes.toString(Charsets.UTF_8))
        assertEquals(sha, VersionSupport.sha256Hex(rawBytes))
        assertEquals(VersionSupport.sha256Hex(canonicalText.toByteArray(Charsets.UTF_8)), sha)

        val indexJson = readIndexFile(store)
        assertEquals("1.0", indexJson.strVal("schema_version"))
        assertEquals(2, indexJson.intVal("revision"))
        val versions = indexJson.arrVal("versions")!!
        assertEquals(1, versions.size)
        assertEquals(entry, versions[0])
        val read = store.readIndex()
        assertFalse(read.corrupt)
        assertEquals(2, read.revision)
        assertEquals(listOf(entry), read.versions)
        assertTrue(read.checkpoints.isEmpty())

        val second = store.createVersion(doc, "第二版", null, VersionSupport.SOURCE_FORMAL, null, now = nowInstant)
        assertEquals(3, second.indexRevision)
        val entry2 = second.entry
        assertNotEquals(id, entry2.strVal("id"))
        assertEquals(JsonNull, entry2["description"])
        assertFalse(entry2.containsKey("source_draft_id"))
        assertEquals(VersionSupport.SOURCE_FORMAL, entry2.strVal("source"))
        assertTrue(File(dir, entry2.strVal("snapshot_path")!!).isFile)
        val read2 = store.readIndex()
        assertEquals(3, read2.revision)
        assertEquals(listOf(id, entry2.strVal("id")), read2.versions.map { it.strVal("id") })
    }

    @Test
    fun createCheckpointFillsDefaultsSessionAndExpiry() {
        val dir = newTempDir()
        val store = SnapshotStore(projectId, dir)
        val doc = initialDoc()
        val created = store.createCheckpoint(
            doc,
            name = null,
            sessionId = "dsn_0123456789ab",
            createdBy = "agent",
            source = VersionSupport.SOURCE_FORMAL,
            sourceDraftId = "drf_bbbbbbbbbbbb",
            reason = VersionSupport.REASON_PRE_RESTORE,
            now = nowInstant,
        )
        assertEquals(2, created.indexRevision)
        val entry = created.entry
        val id = entry.strVal("id")!!
        assertTrue(VersionSupport.CHECKPOINT_ID_PATTERN.matches(id))
        assertEquals("检查点", entry.strVal("name"))
        assertEquals(JsonNull, entry["description"])
        assertEquals("dsn_0123456789ab", entry.strVal("session_id"))
        assertEquals("agent", entry.strVal("created_by"))
        assertEquals(VersionSupport.SOURCE_FORMAL, entry.strVal("source"))
        assertEquals("drf_bbbbbbbbbbbb", entry.strVal("source_draft_id"))
        assertEquals(VersionSupport.REASON_PRE_RESTORE, entry.strVal("reason"))
        assertEquals(VersionSupport.nowIso(nowInstant), entry.strVal("created_at"))
        val expiresAt = entry.strVal("expires_at")!!
        assertEquals("2027-01-05T10:00:00.123Z", expiresAt)
        assertEquals(VersionSupport.expiresAtIso(nowInstant), expiresAt)
        assertEquals(nowInstant.plusSeconds(7 * 86400), VersionSupport.parseTime(expiresAt))
        assertEquals("snapshots/checkpoints/$id.json", entry.strVal("snapshot_path"))
        val file = File(dir, "snapshots/checkpoints/$id.json")
        assertTrue(file.isFile)
        assertEquals(entry.strVal("sha256"), VersionSupport.sha256Hex(file.readBytes()))

        val blankNamed = store.createCheckpoint(
            doc,
            name = "   ",
            sessionId = "dsn_0123456789ab",
            source = VersionSupport.SOURCE_DRAFT,
            now = nowInstant.plusSeconds(1),
        )
        assertEquals("检查点", blankNamed.entry.strVal("name"))
        val named = store.createCheckpoint(
            doc,
            name = "  发布前  ",
            sessionId = "dsn_0123456789ab",
            source = VersionSupport.SOURCE_DRAFT,
            now = nowInstant.plusSeconds(2),
        )
        assertEquals("发布前", named.entry.strVal("name"))
        assertEquals(3, store.listCheckpoints(nowInstant.plusSeconds(10)).size)
    }

    @Test
    fun indexPreservesUnknownRootAndEntryFields() {
        val dir = newTempDir()
        val store = SnapshotStore(projectId, dir)
        val doc = initialDoc()
        val version = store.createVersion(doc, "v1", null, VersionSupport.SOURCE_DRAFT, null, now = nowInstant)
        val indexJson = readIndexFile(store)
        val patchedVersions = indexJson.arrVal("versions")!!.map { element ->
            (element as JsonObject).withKey("custom_entry", JsonPrimitive("keep-entry"))
        }
        val patched = indexJson.withKeys(
            mapOf(
                "custom_root" to JsonPrimitive("keep-root"),
                "versions" to JsonArray(patchedVersions),
            ),
        )
        store.indexFile.writeText(patched.toString(), Charsets.UTF_8)

        val checkpoint = store.createCheckpoint(
            doc,
            sessionId = "dsn_0123456789ab",
            source = VersionSupport.SOURCE_DRAFT,
            now = nowInstant,
        )
        val after = readIndexFile(store)
        assertEquals(JsonPrimitive("keep-root"), after["custom_root"])
        val afterVersions = after.arrVal("versions")!!
        assertEquals(1, afterVersions.size)
        val version0 = afterVersions[0] as JsonObject
        assertEquals(JsonPrimitive("keep-entry"), version0["custom_entry"])
        assertEquals(version.entry.strVal("id"), version0.strVal("id"))
        val afterCheckpoints = after.arrVal("checkpoints")!!
        assertEquals(1, afterCheckpoints.size)
        assertEquals(checkpoint.entry.strVal("id"), (afterCheckpoints[0] as JsonObject).strVal("id"))
        val parsed = store.readIndex()
        assertFalse(parsed.corrupt)
        assertEquals("keep-entry", parsed.versions[0].strVal("custom_entry"))
        assertEquals(JsonPrimitive("keep-root"), parsed.raw["custom_root"])
    }

    @Test
    fun listCheckpointsFiltersExpired() {
        val dir = newTempDir()
        val store = SnapshotStore(projectId, dir)
        val doc = initialDoc()
        val oldNow = Instant.parse("2026-12-01T00:00:00Z")
        val old = store.createCheckpoint(doc, sessionId = "dsn_0123456789ab", source = VersionSupport.SOURCE_DRAFT, now = oldNow)
        assertEquals(1, store.readIndex().checkpoints.size)
        assertTrue(store.listCheckpoints(nowInstant).isEmpty())

        val live = store.createCheckpoint(doc, sessionId = "dsn_0123456789ab", source = VersionSupport.SOURCE_DRAFT, now = nowInstant)
        val liveList = store.listCheckpoints(nowInstant)
        assertEquals(1, liveList.size)
        assertEquals(live.entry.strVal("id"), liveList[0].strVal("id"))
        val indexAfter = store.readIndex()
        assertEquals(1, indexAfter.checkpoints.size)
        assertEquals(live.entry.strVal("id"), indexAfter.checkpoints[0].strVal("id"))
        assertNotEquals(old.entry.strVal("id"), indexAfter.checkpoints[0].strVal("id"))
    }

    @Test
    fun createCheckpointPrunesExpiredAndCapsAt20PerSession() {
        val dir = newTempDir()
        val store = SnapshotStore(projectId, dir)
        val doc = initialDoc()
        val base = Instant.parse("2026-12-29T00:00:00Z")
        val sessionA = "dsn_aaaaaaaaaaaa"
        val sessionB = "dsn_bbbbbbbbbbbb"
        val createdIds = (0 until 22).map { i ->
            store.createCheckpoint(
                doc,
                sessionId = sessionA,
                source = VersionSupport.SOURCE_DRAFT,
                now = base.plusSeconds(i.toLong()),
            ).entry.strVal("id")!!
        }
        val afterA = store.readIndex()
        assertEquals(20, afterA.checkpoints.size)
        assertEquals(createdIds.drop(2), afterA.checkpoints.map { it.strVal("id") })
        assertEquals(23, afterA.revision)
        assertEquals(20, store.listCheckpoints(base.plusSeconds(60)).size)
        assertEquals(createdIds.drop(2), store.listCheckpoints(base.plusSeconds(60)).map { it.strVal("id") })

        val bIds = (0 until 3).map { i ->
            store.createCheckpoint(
                doc,
                sessionId = sessionB,
                source = VersionSupport.SOURCE_DRAFT,
                now = base.plusSeconds(100L + i),
            ).entry.strVal("id")!!
        }
        val afterB = store.readIndex()
        assertEquals(23, afterB.checkpoints.size)
        assertEquals(20, afterB.checkpoints.count { it.strVal("session_id") == sessionA })
        assertEquals(3, afterB.checkpoints.count { it.strVal("session_id") == sessionB })
        assertEquals(
            createdIds.drop(2),
            afterB.checkpoints.filter { it.strVal("session_id") == sessionA }.map { it.strVal("id") },
        )
        assertEquals(
            bIds,
            afterB.checkpoints.filter { it.strVal("session_id") == sessionB }.map { it.strVal("id") },
        )
    }

    @Test
    fun findEntryAndLoadSnapshotRoundTrip() {
        val dir = newTempDir()
        val store = SnapshotStore(projectId, dir)
        val doc = initialDoc()
        val created = store.createVersion(
            doc,
            "v1",
            "desc",
            VersionSupport.SOURCE_DRAFT,
            "drf_0123456789ab",
            now = nowInstant,
        )
        val id = created.entry.strVal("id")!!
        val (found, index) = store.findEntry(VersionSupport.KIND_VERSION, id)
        assertNotNull(found)
        assertEquals(created.entry, found)
        assertEquals(2, index.revision)
        val (missing, missingIndex) = store.findEntry(VersionSupport.KIND_VERSION, "ver_ffffffffffff")
        assertNull(missing)
        assertEquals(2, missingIndex.revision)
        val (wrongKind, _) = store.findEntry(VersionSupport.KIND_CHECKPOINT, id)
        assertNull(wrongKind)

        val loaded = store.loadSnapshot(created.entry)
        assertEquals(doc, loaded)
        assertEquals(projectId, loaded.strVal("project_id"))
        assertEquals(1, loaded.objVal("meta")?.intVal("revision"))

        val checkpoint = store.createCheckpoint(doc, sessionId = "dsn_0123456789ab", source = VersionSupport.SOURCE_DRAFT, now = nowInstant)
        assertEquals(doc, store.loadSnapshot(checkpoint.entry))
        val (foundCheckpoint, _) = store.findEntry(VersionSupport.KIND_CHECKPOINT, checkpoint.entry.strVal("id")!!)
        assertNotNull(foundCheckpoint)
    }

    @Test
    fun loadSnapshotRejectsTamperedMissingAndForeignEntries() {
        val dir = newTempDir()
        val store = SnapshotStore(projectId, dir)
        val doc = initialDoc()
        val created = store.createVersion(doc, "v1", null, VersionSupport.SOURCE_DRAFT, null, now = nowInstant)
        val entry = created.entry
        val snapshotPath = entry.strVal("snapshot_path")!!
        val snapshotFile = File(dir, snapshotPath)
        val original = snapshotFile.readBytes()

        snapshotFile.appendText(" ", Charsets.UTF_8)
        expectSnapshotCorrupt { store.loadSnapshot(entry) }
        snapshotFile.writeBytes(original)
        assertEquals(doc, store.loadSnapshot(entry))

        expectSnapshotCorrupt {
            store.loadSnapshot(entry.withKey("snapshot_path", JsonPrimitive("../outside.json")))
        }
        expectSnapshotCorrupt {
            store.loadSnapshot(entry.withKey("snapshot_path", JsonPrimitive("snapshots/versions/../../outside.json")))
        }
        expectSnapshotCorrupt {
            store.loadSnapshot(entry.withKey("snapshot_path", JsonPrimitive("snapshots/versions/ver_ffffffffffff.json")))
        }
        expectSnapshotCorrupt {
            store.loadSnapshot(entry.withKey("sha256", JsonPrimitive("c".repeat(64))))
        }
        expectSnapshotCorrupt {
            store.loadSnapshot(entry.withKey("sha256", JsonPrimitive("not-a-sha")))
        }
        expectSnapshotCorrupt { store.loadSnapshot(JsonObject(entry - "sha256")) }
        expectSnapshotCorrupt { store.loadSnapshot(JsonObject(entry - "snapshot_path")) }
        val foreignStore = SnapshotStore("project_ffffffffffff", dir)
        expectSnapshotCorrupt { foreignStore.loadSnapshot(entry) }

        snapshotFile.writeText("not json", Charsets.UTF_8)
        val badJsonEntry = entry.withKey("sha256", JsonPrimitive(VersionSupport.sha256Hex(snapshotFile.readBytes())))
        expectSnapshotCorrupt { store.loadSnapshot(badJsonEntry) }
        snapshotFile.writeBytes(original)

        val invalidDoc = JsonObject(doc - "meta")
        snapshotFile.writeBytes((VersionSupport.canonicalJson(invalidDoc) + "\n").toByteArray(Charsets.UTF_8))
        val invalidDocEntry = entry.withKey("sha256", JsonPrimitive(VersionSupport.sha256Hex(snapshotFile.readBytes())))
        expectSnapshotCorrupt { store.loadSnapshot(invalidDocEntry) }
        snapshotFile.writeBytes(original)

        assertTrue(snapshotFile.delete())
        expectSnapshotCorrupt { store.loadSnapshot(entry) }
    }

    @Test
    fun deleteRemovesEntryBumpsRevisionAndDeletesFile() {
        val dir = newTempDir()
        val store = SnapshotStore(projectId, dir)
        val doc = initialDoc()
        val v1 = store.createVersion(doc, "v1", null, VersionSupport.SOURCE_DRAFT, null, now = nowInstant)
        val v2 = store.createVersion(doc, "v2", null, VersionSupport.SOURCE_DRAFT, null, now = nowInstant)
        val ckp = store.createCheckpoint(doc, sessionId = "dsn_0123456789ab", source = VersionSupport.SOURCE_DRAFT, now = nowInstant)
        assertEquals(4, store.readIndex().revision)
        val v1Id = v1.entry.strVal("id")!!
        val v2Id = v2.entry.strVal("id")!!
        val ckpId = ckp.entry.strVal("id")!!
        val v1File = File(dir, v1.entry.strVal("snapshot_path")!!)
        val v2File = File(dir, v2.entry.strVal("snapshot_path")!!)
        val ckpFile = File(dir, ckp.entry.strVal("snapshot_path")!!)
        assertTrue(v1File.isFile)
        assertTrue(v2File.isFile)
        assertTrue(ckpFile.isFile)

        assertTrue(store.delete(VersionSupport.KIND_VERSION, v1Id))
        val afterVersionDelete = store.readIndex()
        assertEquals(5, afterVersionDelete.revision)
        assertEquals(listOf(v2Id), afterVersionDelete.versions.map { it.strVal("id") })
        assertEquals(listOf(ckpId), afterVersionDelete.checkpoints.map { it.strVal("id") })
        assertFalse(v1File.exists())
        assertTrue(v2File.isFile)
        assertTrue(ckpFile.isFile)

        assertFalse(store.delete(VersionSupport.KIND_VERSION, v1Id))
        assertEquals(5, store.readIndex().revision)
        assertFalse(store.delete(VersionSupport.KIND_VERSION, ckpId))
        assertEquals(5, store.readIndex().revision)

        assertTrue(store.delete(VersionSupport.KIND_CHECKPOINT, ckpId))
        val afterCheckpointDelete = store.readIndex()
        assertEquals(6, afterCheckpointDelete.revision)
        assertTrue(afterCheckpointDelete.checkpoints.isEmpty())
        assertEquals(listOf(v2Id), afterCheckpointDelete.versions.map { it.strVal("id") })
        assertFalse(ckpFile.exists())
        assertFalse(store.delete(VersionSupport.KIND_CHECKPOINT, ckpId))
        assertFalse(store.delete(VersionSupport.KIND_VERSION, "ver_ffffffffffff"))
    }

    @Test
    fun corruptIndexIsReportedAndBackedUpBeforeRewrite() {
        val dir = newTempDir()
        val store = SnapshotStore(projectId, dir)
        val doc = initialDoc()
        assertTrue(store.snapshotsDir.mkdirs())
        store.indexFile.writeText("{ broken", Charsets.UTF_8)

        val corrupt = store.readIndex()
        assertTrue(corrupt.corrupt)
        assertNotNull(corrupt.warning)
        assertEquals(1, corrupt.revision)
        assertTrue(corrupt.versions.isEmpty())
        assertTrue(corrupt.checkpoints.isEmpty())
        assertTrue(store.listVersions().isEmpty())
        assertTrue(store.listCheckpoints(nowInstant).isEmpty())

        val created = store.createVersion(doc, "恢复后", null, VersionSupport.SOURCE_DRAFT, null, now = nowInstant)
        assertEquals(2, created.indexRevision)
        val backups = store.snapshotsDir.listFiles().orEmpty().filter { it.name.startsWith("index.json.corrupt-") }
        assertEquals(1, backups.size)
        assertTrue(Regex("^index\\.json\\.corrupt-\\d+$").matches(backups[0].name))
        assertEquals("{ broken", backups[0].readText(Charsets.UTF_8))

        val after = store.readIndex()
        assertFalse(after.corrupt)
        assertEquals(2, after.revision)
        assertEquals(listOf(created.entry.strVal("id")), after.versions.map { it.strVal("id") })
        assertEquals("1.0", readIndexFile(store).strVal("schema_version"))
    }

    @Test
    fun createVersionValidatesNameAndDocument() {
        val dir = newTempDir()
        val store = SnapshotStore(projectId, dir)
        val doc = initialDoc()
        expectEditingError("EDITING_OP_INVALID") {
            store.createVersion(doc, "   ", null, VersionSupport.SOURCE_DRAFT, null, now = nowInstant)
        }
        expectEditingError("EDITING_OP_INVALID") {
            store.createVersion(doc, "长".repeat(121), null, VersionSupport.SOURCE_DRAFT, null, now = nowInstant)
        }
        val noMeta = JsonObject(doc - "meta")
        expectEditingError("EDITING_VALIDATION_FAILED") {
            store.createVersion(noMeta, "无 meta", null, VersionSupport.SOURCE_DRAFT, null, now = nowInstant)
        }
        val foreign = doc.withKey("project_id", JsonPrimitive("project_ffffffffffff"))
        expectEditingError("EDITING_VALIDATION_FAILED") {
            store.createVersion(foreign, "外部项目", null, VersionSupport.SOURCE_DRAFT, null, now = nowInstant)
        }
        expectEditingError("EDITING_VALIDATION_FAILED") {
            store.createCheckpoint(noMeta, source = VersionSupport.SOURCE_DRAFT, now = nowInstant)
        }
        assertTrue(store.listVersions().isEmpty())
        assertTrue(store.readIndex().checkpoints.isEmpty())
        assertFalse(File(dir, "snapshots/versions").exists())
        assertFalse(File(dir, "snapshots/checkpoints").exists())
        assertFalse(store.indexFile.exists())

        val maxName = store.createVersion(doc, "长".repeat(120), null, VersionSupport.SOURCE_DRAFT, null, now = nowInstant)
        assertEquals("长".repeat(120), maxName.entry.strVal("name"))
    }

    // --- ChangeLog ----------------------------------------------------------

    @Test
    fun appendWritesOrderedRecordsWithRevisionsAndExtras() {
        val dir = newTempDir()
        val log = ChangeLog(dir)
        assertTrue(log.readAll().isEmpty())
        val first = log.append(
            actor = "user",
            op = "clip.add",
            summary = "添加片段",
            scope = "sequence",
            docRevision = 4,
            sequenceRevision = 3,
            draftId = "drf_0123456789ab",
            transactionId = "txn_0123456789ab",
            at = baseNow,
            extra = mapOf(
                "item_id" to JsonPrimitive("itm_0123456789ab"),
                "count" to JsonPrimitive(2),
            ),
        )
        assertEquals(1, first.intVal("revision"))
        assertEquals(baseNow, first.strVal("at"))
        assertEquals("user", first.strVal("actor"))
        assertEquals("txn_0123456789ab", first.strVal("transaction_id"))
        assertEquals("clip.add", first.strVal("op"))
        assertEquals("添加片段", first.strVal("summary"))
        assertEquals("sequence", first.strVal("scope"))
        assertEquals(4, first.intVal("doc_revision"))
        assertEquals(3, first.intVal("sequence_revision"))
        assertEquals("drf_0123456789ab", first.strVal("draft_id"))
        assertEquals("itm_0123456789ab", first.strVal("item_id"))
        assertEquals(2, first.intVal("count"))

        val second = log.append(
            actor = "system",
            op = "meta.update",
            summary = "更新元数据",
            scope = "meta",
            docRevision = null,
            sequenceRevision = null,
            draftId = null,
            transactionId = "txn_bbbbbbbbbbbb",
            at = "2026-12-29T11:00:00.000Z",
        )
        assertEquals(2, second.intVal("revision"))
        assertEquals(JsonNull, second["doc_revision"])
        assertEquals(JsonNull, second["sequence_revision"])
        assertEquals(JsonNull, second["draft_id"])

        val all = log.readAll()
        assertEquals(2, all.size)
        assertEquals(listOf(1, 2), all.map { it.intVal("revision") })
        assertEquals(first, all[0])
        assertEquals(second, all[1])
        val file = File(dir, "changes.jsonl")
        assertTrue(file.isFile)
        assertEquals(2, file.readLines(Charsets.UTF_8).count { it.isNotBlank() })
    }

    @Test
    fun readSinceFiltersAndLimitsToLatest() {
        val dir = newTempDir()
        val log = ChangeLog(dir)
        val empty = log.readSince(0)
        assertTrue(empty.first.isEmpty())
        assertEquals(0, empty.second)

        val revisions = (1..5).map { i ->
            log.append(
                actor = "user",
                op = "op$i",
                summary = "记录$i",
                scope = "s",
                docRevision = i,
                sequenceRevision = i,
                draftId = null,
                transactionId = "txn_00000000000$i",
                at = baseNow,
            ).intVal("revision")!!
        }
        assertEquals(listOf(1, 2, 3, 4, 5), revisions)

        val (afterTwo, current) = log.readSince(2)
        assertEquals(listOf(3, 4, 5), afterTwo.map { it.intVal("revision") })
        assertEquals(5, current)

        val (limited, limitedCurrent) = log.readSince(2, limit = 2)
        assertEquals(listOf(4, 5), limited.map { it.intVal("revision") })
        assertEquals(5, limitedCurrent)

        val (allLimited, _) = log.readSince(0, limit = 3)
        assertEquals(listOf(3, 4, 5), allLimited.map { it.intVal("revision") })

        val (none, noneCurrent) = log.readSince(5)
        assertTrue(none.isEmpty())
        assertEquals(5, noneCurrent)

        val (beyond, beyondCurrent) = log.readSince(99)
        assertTrue(beyond.isEmpty())
        assertEquals(5, beyondCurrent)
    }

    @Test
    fun readAllSkipsCorruptLines() {
        val dir = newTempDir()
        val log = ChangeLog(dir)
        log.append(
            actor = "user",
            op = "op",
            summary = "第一条",
            scope = "s",
            docRevision = 1,
            sequenceRevision = 1,
            draftId = null,
            transactionId = "txn_000000000001",
            at = baseNow,
        )
        log.append(
            actor = "user",
            op = "op",
            summary = "第二条",
            scope = "s",
            docRevision = 2,
            sequenceRevision = 2,
            draftId = null,
            transactionId = "txn_000000000002",
            at = baseNow,
        )
        val file = File(dir, "changes.jsonl")
        file.appendText(
            """{ broken
               
not-json
123
{"no_revision":true}
{"revision":"7","summary":"字符串修订号"}
""",
            Charsets.UTF_8,
        )
        val all = log.readAll()
        assertEquals(2, all.size)
        assertEquals(listOf(1, 2), all.map { it.intVal("revision") })

        val third = log.append(
            actor = "system",
            op = "op",
            summary = "第三条",
            scope = "s",
            docRevision = 3,
            sequenceRevision = 3,
            draftId = null,
            transactionId = "txn_000000000003",
            at = baseNow,
        )
        assertEquals(3, third.intVal("revision"))
        val after = log.readAll()
        assertEquals(listOf(1, 2, 3), after.map { it.intVal("revision") })
        assertEquals(listOf("第一条", "第二条", "第三条"), after.map { it.strVal("summary") })
    }

    @Test
    fun rotationSpansFilesAndDeduplicatesRevisions() {
        val dir = newTempDir()
        val log = ChangeLog(dir, maxFileBytes = 10)
        for (i in 1..10) {
            val record = log.append(
                actor = "user",
                op = "op",
                summary = "记录$i",
                scope = "s",
                docRevision = i,
                sequenceRevision = i,
                draftId = null,
                transactionId = "txn_0000000000" + i.toString().padStart(2, '0'),
                at = baseNow,
            )
            assertEquals(i, record.intVal("revision"))
        }
        assertTrue(File(dir, "changes.jsonl").isFile)
        for (i in 1..ChangeLog.ROTATED_FILES) {
            assertTrue("changes.jsonl.$i should exist", File(dir, "changes.jsonl.$i").isFile)
        }
        assertFalse(File(dir, "changes.jsonl.6").exists())

        val all = log.readAll()
        assertEquals(listOf(5, 6, 7, 8, 9, 10), all.map { it.intVal("revision") })
        assertEquals(listOf("记录5", "记录6", "记录7", "记录8", "记录9", "记录10"), all.map { it.strVal("summary") })

        val dedupDir = newTempDir()
        val dedupLog = ChangeLog(dedupDir, maxFileBytes = 10)
        val first = dedupLog.append(
            actor = "user",
            op = "a",
            summary = "原始",
            scope = "s",
            docRevision = 1,
            sequenceRevision = 1,
            draftId = null,
            transactionId = "txn_000000000001",
            at = baseNow,
        )
        val second = dedupLog.append(
            actor = "user",
            op = "b",
            summary = "第二",
            scope = "s",
            docRevision = 2,
            sequenceRevision = 2,
            draftId = null,
            transactionId = "txn_000000000002",
            at = baseNow,
        )
        assertEquals(1, first.intVal("revision"))
        assertEquals(2, second.intVal("revision"))
        val baseFile = File(dedupDir, "changes.jsonl")
        val rotatedFile = File(dedupDir, "changes.jsonl.1")
        assertTrue(baseFile.isFile)
        assertTrue(rotatedFile.isFile)
        baseFile.appendText("""{"revision":1,"summary":"重复覆盖","actor":"user"}""" + "\n", Charsets.UTF_8)
        val merged = dedupLog.readAll()
        assertEquals(listOf(1, 2), merged.map { it.intVal("revision") })
        assertEquals("重复覆盖", merged[0].strVal("summary"))
        assertEquals("第二", merged[1].strVal("summary"))
    }

    @Test
    fun concurrentAppendsProduceUniqueSequentialRevisions() {
        val dir = newTempDir()
        val log = ChangeLog(dir)
        val pool = Executors.newFixedThreadPool(4)
        try {
            val tasks = (1..24).map { i ->
                Callable {
                    log.append(
                        actor = "worker$i",
                        op = "op",
                        summary = "并发$i",
                        scope = "s",
                        docRevision = i,
                        sequenceRevision = null,
                        draftId = null,
                        transactionId = "txn_0000000000" + i.toString().padStart(2, '0'),
                        at = baseNow,
                    )
                }
            }
            val results = pool.invokeAll(tasks).map { it.get() }
            assertEquals(24, results.size)
            assertEquals((1..24).toList(), results.map { it.intVal("revision")!! }.sorted())
            val all = log.readAll()
            assertEquals((1..24).toList(), all.map { it.intVal("revision") })
            assertEquals((1..24).map { "并发$it" }.toSet(), all.map { it.strVal("summary") }.toSet())
        } finally {
            pool.shutdownNow()
        }
    }
}
