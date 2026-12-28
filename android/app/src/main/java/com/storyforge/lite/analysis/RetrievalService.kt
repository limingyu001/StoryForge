package com.storyforge.lite.analysis

import com.storyforge.lite.data.AnalysisRepository
import com.storyforge.lite.data.StoredChunkRow
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import kotlin.math.ceil
import kotlin.math.max

/** In-process vector retrieval over active analysis chunks (float32 dot product, PC score/dedupe/quota semantics). */
class RetrievalService(
    private val embeddingService: EmbeddingService,
    private val repository: AnalysisRepository,
) {
    private data class Ranked(val row: StoredChunkRow, val score: Double)
    private data class Candidate(val row: StoredChunkRow, val score: Double, val metadata: JsonObject)

    fun search(
        projectId: String,
        query: String,
        mediaId: String?,
        kinds: List<String>?,
        startMs: Int?,
        endMs: Int?,
        topK: Int,
    ): JsonObject {
        val trimmed = query.trim()
        if (trimmed.isEmpty()) {
            return buildJsonObject {
                put("query", query)
                put("results", JsonArray(emptyList()))
            }
        }
        val k = topK.coerceIn(1, 50)
        val queryVector = embeddingService.embedTexts(listOf(trimmed), "query").vectors.first()
        if (queryVector.size != AnalysisConfig.EMBEDDING_DIM) {
            throw ModelCallException("查询向量的维度不符：期望 1024，实际 " + queryVector.size)
        }
        val cleanedKinds = (kinds ?: emptyList()).filter { it.isNotBlank() }
        val rows = repository.loadActiveChunks(projectId, mediaId, cleanedKinds, startMs, endMs)
        val ranked = rows.mapNotNull { row ->
            val vector = EmbeddingService.decode(row.embedding) ?: return@mapNotNull null
            var dot = 0f
            for (index in 0 until AnalysisConfig.EMBEDDING_DIM) dot += vector[index] * queryVector[index]
            Ranked(row, dot.toDouble())
        }.sortedWith(compareByDescending<Ranked> { it.score }.thenBy { it.row.id })

        val limit = max(k * 5, k)
        val seen = HashSet<String>()
        val candidates = ArrayList<Candidate>()
        for (item in ranked.take(limit)) {
            val key = item.row.runId + "\u0000" + item.row.chunkKey
            if (!seen.add(key)) continue
            val metadata = runCatching { AnalysisJson.parseLooseObject(item.row.metadata) }.getOrNull() ?: JsonObject(emptyMap())
            candidates.add(Candidate(item.row, roundScore(item.score), metadata))
        }
        if (candidates.isEmpty()) {
            return buildJsonObject {
                put("query", query)
                put("results", JsonArray(emptyList()))
            }
        }
        val effectiveKinds = if (cleanedKinds.isNotEmpty()) cleanedKinds else candidates.map { it.row.kind }.distinct().sorted()
        val quota = max(1, ceil(k.toDouble() / max(1, effectiveKinds.size)).toInt())
        val counts = HashMap<String, Int>()
        val selected = ArrayList<Candidate>()
        val selectedKeys = HashSet<String>()
        for (item in candidates) {
            if (selected.size >= k) break
            if ((counts[item.row.kind] ?: 0) >= quota) continue
            selected.add(item)
            selectedKeys.add(item.row.runId + "\u0000" + item.row.chunkKey)
            counts[item.row.kind] = (counts[item.row.kind] ?: 0) + 1
        }
        if (selected.size < k) {
            for (item in candidates) {
                val key = item.row.runId + "\u0000" + item.row.chunkKey
                if (key in selectedKeys) continue
                selected.add(item)
                selectedKeys.add(key)
                if (selected.size >= k) break
            }
        }
        selected.sortWith(compareByDescending<Candidate> { it.score })
        val results = buildJsonArray {
            for (item in selected) {
                add(buildJsonObject {
                    put("run_id", item.row.runId)
                    put("media_id", item.row.mediaId)
                    put("media_file_name", item.row.mediaFileName)
                    put("kind", item.row.kind)
                    put("ref", item.row.ref)
                    put("scene_id", item.row.sceneId?.let { JsonPrimitive(it) } ?: JsonNull)
                    put("span", buildJsonObject {
                        put("start_ms", item.row.startMs?.let { JsonPrimitive(it) } ?: JsonNull)
                        put("end_ms", item.row.endMs?.let { JsonPrimitive(it) } ?: JsonNull)
                    })
                    put("score", item.score)
                    put("text", item.row.text)
                    put("metadata", AnalysisJson.publicMetadata(item.metadata))
                })
            }
        }
        return buildJsonObject {
            put("query", query)
            put("results", results)
        }
    }

    private fun roundScore(score: Double): Double {
        val clamped = score.coerceIn(-1.0, 1.0)
        return Math.round(clamped * 10000.0) / 10000.0
    }
}
