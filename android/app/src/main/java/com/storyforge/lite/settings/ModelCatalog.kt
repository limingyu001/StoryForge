package com.storyforge.lite.settings

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import kotlinx.serialization.json.contentOrNull

data class PurposeMeta(
    val key: String,
    val label: String,
    val provider: String,
    val kind: String,
    val protocol: String?,
    val authHeader: String,
    val defaultBaseUrl: String,
    val defaultModel: String,
    val defaultParams: JsonObject,
)

object ModelCatalog {
    const val DASHSCOPE_BASE = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    const val DASHSCOPE_ROOT = "https://dashscope.aliyuncs.com"
    const val MIMO_BASE = "https://api.xiaomimimo.com/v1"
    const val EMBEDDING_DIM = 1024

    val purposes: List<PurposeMeta> = listOf(
        PurposeMeta(
            "director", "导演", "dashscope", "chat", null, "bearer", DASHSCOPE_BASE, "qwen3.8-flash",
            buildJsonObject {
                put("temperature", 0.7)
                put("max_output_tokens", 4096)
                put("timeout_seconds", 120)
                put("max_retries", 2)
            },
        ),
        PurposeMeta(
            "editor", "剪辑", "dashscope", "chat", null, "bearer", DASHSCOPE_BASE, "qwen3.8-flash",
            buildJsonObject {
                put("temperature", 0.2)
                put("max_output_tokens", 4096)
                put("timeout_seconds", 120)
                put("max_retries", 2)
            },
        ),
        PurposeMeta(
            "vision", "视觉", "dashscope", "chat", null, "bearer", DASHSCOPE_BASE, "qwen3.8-flash",
            buildJsonObject {
                put("temperature", 0.0)
                put("max_output_tokens", 4096)
                put("timeout_seconds", 120)
                put("max_retries", 3)
            },
        ),
        PurposeMeta(
            "embedding", "向量", "dashscope", "embedding", "dashscope_native", "bearer", DASHSCOPE_BASE,
            "qwen3.7-text-embedding-flash",
            buildJsonObject {
                put("embedding_dim", EMBEDDING_DIM)
                put("batch_size", 16)
                put("timeout_seconds", 60)
                put("max_retries", 3)
            },
        ),
        PurposeMeta(
            "asr", "语音识别", "xiaomimimo", "asr", null, "api-key", MIMO_BASE, "mimo-v2.5-asr",
            buildJsonObject {
                put("language", "auto")
                put("timeout_seconds", 120)
                put("max_retries", 3)
                put("max_base64_bytes", 9_500_000)
                put("payload_style", "data_uri")
            },
        ),
        PurposeMeta(
            "tts", "语音合成", "xiaomimimo", "tts", null, "api-key", MIMO_BASE, "mimo-v2.5-tts",
            buildJsonObject {
                put("voice", "mimo_default")
                put("timeout_seconds", 120)
                put("max_chars", 2000)
                put("max_retries", 1)
            },
        ),
    )

    val byKey: Map<String, PurposeMeta> = purposes.associateBy { it.key }
    val dashscopePurposeKeys = setOf("director", "editor", "vision", "embedding")
    val mimoPurposeKeys = setOf("asr", "tts")

    fun defaultEntry(meta: PurposeMeta): JsonObject = buildJsonObject {
        put("provider", meta.provider)
        if (meta.protocol != null) put("protocol", meta.protocol)
        put("base_url", meta.defaultBaseUrl)
        put("api_key", "")
        put("model", meta.defaultModel)
        put("custom_model", "")
        put("params", meta.defaultParams)
        put("capability_overrides", buildJsonObject {})
        put("updated_at", JsonNull)
        put("source", "none")
    }

    const val DEFAULT_ASSET_LIBRARY_BASE_URL = "https://8.156.41.171:8443/storyforge/api/v1"
    const val DEFAULT_ASSET_LIBRARY_HOST_HEADER = "storyforge.starring.asia"
    const val DEFAULT_ASSET_LIBRARY_VERIFY_TLS = false

    fun defaultAssetLibrary(): JsonObject = buildJsonObject {
        put("base_url", DEFAULT_ASSET_LIBRARY_BASE_URL)
        put("agent_key", "")
        put("verify_tls", DEFAULT_ASSET_LIBRARY_VERIFY_TLS)
        put("host_header", DEFAULT_ASSET_LIBRARY_HOST_HEADER)
        put("sources", buildJsonObject {
            put("base_url", "default")
            put("agent_key", "none")
        })
        put("migrated_at", JsonNull)
        put("updated_at", JsonNull)
    }

    fun emptyAssetLibrary(): JsonObject = defaultAssetLibrary()

    fun emptySettings(): JsonObject = buildJsonObject {
        put("schema_version", 2)
        put("legacy_migrated_at", JsonNull)
        put("legacy_sources", buildJsonArray {})
        put("purposes", buildJsonObject {
            purposes.forEach { meta -> put(meta.key, defaultEntry(meta)) }
        })
        put("asset_library", emptyAssetLibrary())
    }
}

fun JsonObject.str(key: String): String = (this[key] as? JsonPrimitive)?.contentOrNull?.trim().orEmpty()
fun JsonObject.strOrNull(key: String): String? {
    val primitive = this[key] as? JsonPrimitive ?: return null
    if (primitive is JsonNull) return null
    return primitive.contentOrNull
}
fun JsonObject.boolOrFalse(key: String): Boolean = (this[key] as? JsonPrimitive)?.contentOrNull == "true"
fun JsonArray.objects(): List<JsonObject> = mapNotNull { it as? JsonObject }
fun JsonElement.asObjectOrNull(): JsonObject? = this as? JsonObject
