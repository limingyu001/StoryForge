package com.storyforge.lite.analysis

import com.storyforge.lite.data.AnalysisRepository
import java.nio.ByteBuffer
import java.nio.ByteOrder
import kotlin.math.min
import kotlin.math.sqrt

/** PC-compatible embedding pipeline: 1024-dim, L2-normalized, SQLite cache, protocol-aware batching. */
class EmbeddingService(
    private val cloud: CloudModelClient,
    private val repository: AnalysisRepository,
) {
    data class EmbeddingOutcome(
        val vectors: List<FloatArray>,
        val cacheHits: Int,
        val apiCalls: Int,
        val model: String,
        val dim: Int,
    )

    fun embedTexts(texts: List<String>, textType: String = "document"): EmbeddingOutcome {
        val target = cloud.requirePurpose("embedding")
        val model = target.model
        val dim = AnalysisConfig.EMBEDDING_DIM
        if (texts.isEmpty()) return EmbeddingOutcome(emptyList(), 0, 0, model, dim)
        val unique = LinkedHashMap<String, String>()
        for (text in texts) unique.putIfAbsent(AnalysisJson.sha256Hex(text), text)
        val hashes = unique.keys.toList()
        val cached = HashMap<String, FloatArray>()
        for ((digest, blob) in repository.getEmbeddingCache(hashes, model, dim)) {
            val vector = decode(blob, dim) ?: continue
            cached[digest] = vector
        }
        val cacheHits = cached.size
        val missing = hashes.filter { it !in cached }
        var apiCalls = 0
        val batchSize = if ((target.protocol ?: "dashscope_native") == "dashscope_native") {
            AnalysisConfig.EMBEDDING_BATCH_NATIVE
        } else {
            AnalysisConfig.EMBEDDING_BATCH_OPENAI
        }
        var start = 0
        while (start < missing.size) {
            val batchHashes = missing.subList(start, min(start + batchSize, missing.size))
            val batchTexts = batchHashes.map { unique[it]!! }
            val vectors = cloud.embed(batchTexts, textType)
            apiCalls += 1
            if (vectors.size != batchTexts.size) throw ModelCallException("Embedding 返回数量与请求不一致")
            val prepared = ArrayList<Triple<String, FloatArray, ByteArray>>()
            for (index in batchHashes.indices) {
                val normalized = normalize(vectors[index])
                cached[batchHashes[index]] = normalized
                prepared.add(Triple(batchHashes[index], normalized, encode(normalized)))
            }
            repository.putEmbeddingCache(prepared, model, dim)
            start += batchSize
        }
        val result = texts.map { text ->
            cached[AnalysisJson.sha256Hex(text)] ?: throw ModelCallException("Embedding 结果缺失")
        }
        return EmbeddingOutcome(result, cacheHits, apiCalls, model, dim)
    }

    fun normalize(vector: FloatArray): FloatArray {
        var sum = 0.0
        for (value in vector) {
            if (!value.isFinite()) throw ModelCallException("Embedding 向量包含非有限数值")
            sum += value.toDouble() * value.toDouble()
        }
        val norm = sqrt(sum)
        if (!norm.isFinite() || norm <= 0.0) throw ModelCallException("Embedding 向量无法归一化")
        return FloatArray(vector.size) { index -> (vector[index] / norm).toFloat() }
    }

    companion object {
        fun encode(vector: FloatArray): ByteArray {
            if (vector.size != AnalysisConfig.EMBEDDING_DIM) {
                throw IllegalArgumentException("Embedding 维度不符：期望 1024，实际 " + vector.size)
            }
            for (value in vector) if (!value.isFinite()) throw IllegalArgumentException("Embedding 含非有限数值")
            val buffer = ByteBuffer.allocate(AnalysisConfig.EMBEDDING_BYTES).order(ByteOrder.LITTLE_ENDIAN)
            buffer.asFloatBuffer().put(vector)
            return buffer.array()
        }

        fun decode(bytes: ByteArray, dim: Int = AnalysisConfig.EMBEDDING_DIM): FloatArray? {
            if (bytes.size != dim * 4) return null
            val buffer = ByteBuffer.wrap(bytes).order(ByteOrder.LITTLE_ENDIAN)
            val out = FloatArray(dim)
            buffer.asFloatBuffer().get(out)
            for (value in out) if (!value.isFinite()) return null
            return out
        }
    }
}
