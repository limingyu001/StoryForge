package com.storyforge.lite.analysis

import android.util.Base64
import com.storyforge.lite.editing.AudioStudioSupport
import com.storyforge.lite.settings.ModelCatalog
import com.storyforge.lite.settings.ModelSettingsStore
import com.storyforge.lite.settings.PurposeConfig
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.put
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import java.io.IOException
import java.net.SocketTimeoutException
import java.util.concurrent.TimeUnit
import kotlin.math.max

class ModelNotConfiguredException(purposeLabel: String) :
    Exception("未配置「$purposeLabel」模型：请到「设置 → 模型服务」填写 API Key 后重试")

class ModelCallException(
    message: String,
    val retryable: Boolean = false,
    val statusCode: Int? = null,
) : Exception(message)

sealed interface ContentPart {
    data class Text(val text: String) : ContentPart
    data class Image(val bytes: ByteArray, val mime: String = "image/jpeg") : ContentPart
}

/**
 * Minimal GPT-style cloud client that mirrors the PC model_gateway request shapes:
 * vision/aggregation -> chat/completions, ASR -> chat/completions + input_audio, embedding -> native or OpenAI.
 * Keys never appear in logs or exception messages.
 */
class CloudModelClient(private val settings: ModelSettingsStore) {
    private val json = Json { ignoreUnknownKeys = true }
    private val client = OkHttpClient.Builder()
        .connectTimeout(15, TimeUnit.SECONDS)
        .readTimeout(180, TimeUnit.SECONDS)
        .writeTimeout(120, TimeUnit.SECONDS)
        .build()

    fun requirePurpose(purpose: String): PurposeConfig {
        val meta = ModelCatalog.byKey[purpose] ?: throw ModelCallException("未知模型用途：$purpose")
        val target = settings.getPurpose(purpose) ?: throw ModelNotConfiguredException(meta.label)
        if (target.apiKey.isBlank() || target.model.isBlank() || target.baseUrl.isBlank()) {
            throw ModelNotConfiguredException(meta.label)
        }
        if (!target.baseUrl.startsWith("http://") && !target.baseUrl.startsWith("https://")) {
            throw ModelCallException("「${meta.label}」base_url 必须以 http:// 或 https:// 开头")
        }
        return target
    }

    fun defaultRetries(purpose: String): Int {
        val value = ((settings.getParams(purpose)["max_retries"] as? JsonPrimitive)?.takeIf { !it.isString })?.intOrNull
        return (value ?: 2).coerceIn(1, 4)
    }

    fun chatText(
        purpose: String,
        prompt: String,
        temperature: Double? = null,
        maxTokens: Int = 4096,
        maxRetries: Int = defaultRetries(purpose),
    ): String {
        val messages = buildJsonArray {
            add(buildJsonObject {
                put("role", "user")
                put("content", prompt)
            })
        }
        return chatCompletion(requirePurpose(purpose), messages, temperature, maxTokens, maxRetries)
    }

    /** Multi-turn chat (system + conversation) for the agent loops; same transport/retries as chatText. */
    fun chatMessages(
        purpose: String,
        messages: JsonArray,
        temperature: Double? = null,
        maxTokens: Int = 4096,
        maxRetries: Int = defaultRetries(purpose),
    ): String = chatCompletion(requirePurpose(purpose), messages, temperature, maxTokens, maxRetries)

    fun visionChat(
        purpose: String,
        parts: List<ContentPart>,
        temperature: Double? = null,
        maxTokens: Int = 4096,
        maxRetries: Int = defaultRetries(purpose),
    ): String {
        val content = buildJsonArray {
            for (part in parts) {
                when (part) {
                    is ContentPart.Text -> add(buildJsonObject {
                        put("type", "text")
                        put("text", part.text)
                    })
                    is ContentPart.Image -> add(buildJsonObject {
                        put("type", "image_url")
                        put("image_url", buildJsonObject {
                            put("url", "data:${part.mime};base64," + Base64.encodeToString(part.bytes, Base64.NO_WRAP))
                        })
                    })
                }
            }
        }
        val messages = buildJsonArray {
            add(buildJsonObject {
                put("role", "user")
                put("content", content)
            })
        }
        return chatCompletion(requirePurpose(purpose), messages, temperature, maxTokens, maxRetries)
    }

    private fun chatCompletion(
        target: PurposeConfig,
        messages: JsonArray,
        temperature: Double?,
        maxTokens: Int,
        maxRetries: Int,
    ): String {
        val url = target.baseUrl.trimEnd('/') + "/chat/completions"
        var includeThinking = target.provider == "dashscope"
        var thinkingTriedRemoval = false
        val attempts = max(1, maxRetries)
        var attempt = 0
        var lastError: ModelCallException? = null
        while (attempt < attempts) {
            attempt += 1
            val body = buildJsonObject {
                put("model", target.model)
                put("messages", messages)
                if (temperature != null) put("temperature", temperature)
                put("max_tokens", maxTokens)
                if (includeThinking) put("enable_thinking", false)
            }
            try {
                val response = post(target, url, body)
                if (response.code in 200..299) {
                    val text = parseChatText(response.body)
                    if (text.isNotBlank()) return text
                    lastError = ModelCallException("模型返回空内容", retryable = true)
                } else if (response.code == 400 || response.code == 422) {
                    val message = upstreamMessage(response.body)
                    if (includeThinking && !thinkingTriedRemoval &&
                        (message.contains("think", true) || message.contains("reasoning", true))
                    ) {
                        includeThinking = false
                        thinkingTriedRemoval = true
                        attempt -= 1
                        continue
                    }
                    throw failureFor(target, response.code, message)
                } else if (response.code == 401 || response.code == 403) {
                    throw failureFor(target, response.code, upstreamMessage(response.body))
                } else if (isRetryableStatus(response.code)) {
                    lastError = failureFor(target, response.code, upstreamMessage(response.body))
                } else {
                    throw failureFor(target, response.code, upstreamMessage(response.body))
                }
            } catch (error: IOException) {
                lastError = networkFailure(target, error)
            } catch (error: ModelCallException) {
                if (!error.retryable) throw error
                lastError = error
            }
            if (attempt < attempts) sleepBeforeRetry(attempt)
        }
        throw lastError ?: ModelCallException("模型请求失败，请稍后重试")
    }

    fun transcribe(audioBytes: ByteArray, language: String, mime: String = "audio/wav"): String {
        val target = requirePurpose("asr")
        val url = target.baseUrl.trimEnd('/') + "/chat/completions"
        var payloadStyle = "data_uri"
        var styleFallbackUsed = false
        val attempts = max(1, defaultRetries("asr"))
        var attempt = 0
        var lastError: ModelCallException? = null
        while (attempt < attempts) {
            attempt += 1
            val encodedLength = Base64.encodeToString(audioBytes, Base64.NO_WRAP).length
            val dataLength = if (payloadStyle == "raw_base64") encodedLength else 13 + mime.length + encodedLength
            if (dataLength > 9_500_000) {
                throw ModelCallException("ASR 请求体超过大小上限（" + dataLength + " > 9500000 字节）")
            }
            val payload = asrPayload(target.model, audioBytes, language, payloadStyle, mime)
            try {
                val response = post(target, url, payload)
                if (response.code in 200..299) return parseTranscript(response.body)
                val message = upstreamMessage(response.body)
                val lower = message.lowercase()
                if (payloadStyle == "data_uri" && !styleFallbackUsed && (response.code == 400 || response.code == 422) &&
                    listOf("format", "data", "url", "audio").any { lower.contains(it) }
                ) {
                    payloadStyle = "raw_base64"
                    styleFallbackUsed = true
                    attempt -= 1
                    continue
                }
                if (response.code == 401 || response.code == 403) throw failureFor(target, response.code, message)
                if (isRetryableStatus(response.code)) {
                    lastError = failureFor(target, response.code, message)
                } else {
                    throw failureFor(target, response.code, message)
                }
            } catch (error: IOException) {
                lastError = networkFailure(target, error)
            } catch (error: ModelCallException) {
                if (!error.retryable) throw error
                lastError = error
            }
            if (attempt < attempts) sleepBeforeRetry(attempt)
        }
        throw lastError ?: ModelCallException("语音识别请求失败，请稍后重试")
    }

    /**
     * MiMo TTS (P16): POST /chat/completions with messages [optional style user, assistant text] and
     * audio {format:"wav", voice}. Returns decoded WAV bytes; parse/audio errors surface as
     * non-retryable ModelCallException with sanitized messages (API key never included).
     */
    fun synthesizeTts(text: String, voice: String? = null, style: String? = null): ByteArray {
        val target = requirePurpose("tts")
        val url = target.baseUrl.trimEnd('/') + "/chat/completions"
        val payload = AudioStudioSupport.buildMimoTtsPayload(target.model, text, voice, style)
        val attempts = max(1, defaultRetries("tts"))
        var attempt = 0
        var lastError: ModelCallException? = null
        while (attempt < attempts) {
            attempt += 1
            try {
                val response = post(target, url, payload)
                if (response.code in 200..299) {
                    return try {
                        AudioStudioSupport.parseMimoTtsResponse(response.body)
                    } catch (error: AudioStudioSupport.TtsResponseException) {
                        throw ModelCallException(sanitize(error.message.orEmpty(), target.apiKey).take(260))
                    }
                }
                val message = upstreamMessage(response.body)
                if (response.code == 401 || response.code == 403) throw failureFor(target, response.code, message)
                if (isRetryableStatus(response.code)) {
                    lastError = failureFor(target, response.code, message)
                } else {
                    throw failureFor(target, response.code, message)
                }
            } catch (error: IOException) {
                lastError = networkFailure(target, error)
            } catch (error: ModelCallException) {
                if (!error.retryable) throw error
                lastError = error
            }
            if (attempt < attempts) sleepBeforeRetry(attempt)
        }
        throw lastError ?: ModelCallException("语音合成请求失败，请稍后重试")
    }

    private fun asrPayload(model: String, audioBytes: ByteArray, language: String, style: String, mime: String): JsonObject {
        val encoded = Base64.encodeToString(audioBytes, Base64.NO_WRAP)
        val audioPart = if (style == "raw_base64") {
            buildJsonObject {
                put("data", encoded)
                put("format", "wav")
            }
        } else {
            buildJsonObject { put("data", "data:$mime;base64,$encoded") }
        }
        return buildJsonObject {
            put("model", model)
            put("messages", buildJsonArray {
                add(buildJsonObject {
                    put("role", "user")
                    put("content", buildJsonArray {
                        add(buildJsonObject {
                            put("type", "input_audio")
                            put("input_audio", audioPart)
                        })
                    })
                })
            })
            if (language.isNotBlank()) {
                put("asr_options", buildJsonObject { put("language", language) })
            }
        }
    }

    /** Sends one batch; the caller keeps batches within provider limits. */
    fun embed(texts: List<String>, textType: String): List<FloatArray> {
        val target = requirePurpose("embedding")
        val protocol = target.protocol ?: "dashscope_native"
        val url: String
        val body: JsonObject
        if (protocol == "dashscope_native") {
            url = dashscopeNativeUrl(target.baseUrl)
            body = buildJsonObject {
                put("model", target.model)
                put("input", buildJsonObject {
                    put("texts", buildJsonArray { texts.forEach { add(JsonPrimitive(it)) } })
                })
                put("parameters", buildJsonObject { put("text_type", textType) })
            }
        } else {
            url = target.baseUrl.trimEnd('/') + "/embeddings"
            body = buildJsonObject {
                put("model", target.model)
                put("input", buildJsonArray { texts.forEach { add(JsonPrimitive(it)) } })
                put("dimensions", AnalysisConfig.EMBEDDING_DIM)
            }
        }
        var withoutParameters = false
        var parameterFallbackUsed = false
        val attempts = max(1, defaultRetries("embedding"))
        var attempt = 0
        var lastError: ModelCallException? = null
        while (attempt < attempts) {
            attempt += 1
            val localBody = if (withoutParameters) JsonObject(body.filterKeys { it != "parameters" }) else body
            try {
                val response = post(target, url, localBody)
                if (response.code in 200..299) {
                    return parseEmbeddingResponse(response.body, protocol, texts.size)
                }
                val message = upstreamMessage(response.body)
                if (protocol == "dashscope_native" && !parameterFallbackUsed &&
                    (response.code == 400 || response.code == 422) && body.containsKey("parameters")
                ) {
                    withoutParameters = true
                    parameterFallbackUsed = true
                    attempt -= 1
                    continue
                }
                if (response.code == 401 || response.code == 403) throw failureFor(target, response.code, message)
                if (isRetryableStatus(response.code)) {
                    lastError = failureFor(target, response.code, message)
                } else {
                    throw failureFor(target, response.code, message)
                }
            } catch (error: IOException) {
                lastError = networkFailure(target, error)
            } catch (error: ModelCallException) {
                if (!error.retryable) throw error
                lastError = error
            }
            if (attempt < attempts) sleepBeforeRetry(attempt)
        }
        throw lastError ?: ModelCallException("向量请求失败，请稍后重试")
    }

    private fun parseEmbeddingResponse(body: String, protocol: String, expected: Int): List<FloatArray> {
        val root = runCatching { json.parseToJsonElement(body) as? JsonObject }.getOrNull()
            ?: throw ModelCallException("Embedding 响应不是合法 JSON")
        val candidates: JsonArray? = if (protocol == "dashscope_native") {
            val output = root["output"] as? JsonObject
            (output?.get("embeddings") as? JsonArray)
                ?: (output?.get("data") as? JsonArray)
                ?: (root["data"] as? JsonArray)
        } else {
            root["data"] as? JsonArray
        }
        if (candidates == null) throw ModelCallException("Embedding 响应缺少向量列表")
        val ordered = ArrayList<Pair<Int, FloatArray>>()
        for ((position, item) in candidates.withIndex()) {
            var textIndex = position
            val vectorElement: JsonElement? = if (item is JsonObject) {
                (item["text_index"] as? JsonPrimitive)?.intOrNull?.let { textIndex = it }
                    ?: (item["index"] as? JsonPrimitive)?.intOrNull?.let { textIndex = it }
                item["embedding"]
            } else item
            val vectorArray = vectorElement as? JsonArray ?: throw ModelCallException("Embedding 响应向量为空")
            val vector = FloatArray(vectorArray.size)
            for (i in vectorArray.indices) {
                val value = (vectorArray[i] as? JsonPrimitive)?.contentOrNull?.toDoubleOrNull()
                    ?: throw ModelCallException("Embedding 向量包含非数值")
                vector[i] = value.toFloat()
            }
            if (vector.size != AnalysisConfig.EMBEDDING_DIM) {
                throw ModelCallException("Embedding 维度不符：期望 ${AnalysisConfig.EMBEDDING_DIM}，实际 ${vector.size}。向量列固定 1024 维，换模型需迁移数据库。")
            }
            ordered += textIndex to vector
        }
        if (ordered.size != expected) {
            throw ModelCallException("Embedding 数量不符：期望 $expected，实际 ${ordered.size}")
        }
        ordered.sortBy { it.first }
        return ordered.map { it.second }
    }

    private fun dashscopeNativeUrl(baseUrl: String): String {
        var root = baseUrl.trim().trimEnd('/')
        for (suffix in listOf("/compatible-mode/v1", "/compatible-mode")) {
            if (root.endsWith(suffix)) root = root.removeSuffix(suffix)
        }
        root = root.trimEnd('/')
        return if (root.endsWith("/api/v1")) {
            "$root/services/embeddings/text-embedding/text-embedding"
        } else {
            "$root/api/v1/services/embeddings/text-embedding/text-embedding"
        }
    }

    private fun parseChatText(body: String): String {
        val payload = runCatching { json.parseToJsonElement(body) as? JsonObject }.getOrNull() ?: return ""
        return contentText(payload)
    }

    private fun parseTranscript(body: String): String {
        val payload = runCatching { json.parseToJsonElement(body) as? JsonObject }.getOrNull()
            ?: throw ModelCallException("ASR 响应不是合法 JSON")
        val choices = payload["choices"] as? JsonArray
        if (choices == null || choices.isEmpty()) throw ModelCallException("ASR 响应缺少 choices")
        val message = (choices[0] as? JsonObject)?.get("message") as? JsonObject
        return contentTextFromContent(message?.get("content"))
    }

    private fun contentText(payload: JsonObject): String {
        val choices = payload["choices"] as? JsonArray
        if (choices == null || choices.isEmpty()) throw ModelCallException("模型响应缺少 choices")
        val message = (choices[0] as? JsonObject)?.get("message") as? JsonObject
        return contentTextFromContent(message?.get("content"))
    }

    private fun contentTextFromContent(content: JsonElement?): String {
        return when (content) {
            is JsonPrimitive -> content.contentOrNull.orEmpty().trim()
            is JsonArray -> content.mapNotNull { item ->
                when (item) {
                    is JsonObject -> (item["text"] as? JsonPrimitive)?.contentOrNull
                    is JsonPrimitive -> item.contentOrNull
                    else -> null
                }
            }.joinToString("").trim()
            else -> ""
        }
    }

    private fun post(target: PurposeConfig, url: String, payload: JsonObject): HttpResult {
        val builder = Request.Builder()
            .url(url)
            .header("Accept", "application/json")
            .post(payload.toString().toRequestBody(JSON_MEDIA))
        if (target.authHeader == "api-key") builder.header("api-key", target.apiKey)
        else builder.header("Authorization", "Bearer " + target.apiKey)
        client.newCall(builder.build()).execute().use { response ->
            return HttpResult(response.code, response.body?.string().orEmpty())
        }
    }

    private fun isRetryableStatus(code: Int): Boolean =
        code == 408 || code == 409 || code == 425 || code == 429 || code >= 500

    private fun failureFor(target: PurposeConfig, code: Int, upstream: String): ModelCallException {
        val message = when (code) {
            401, 403 -> "API Key 无效或已过期（HTTP $code），请检查「设置 → 模型服务」"
            404 -> "接口或模型不存在（HTTP 404）"
            429 -> "请求过于频繁或额度不足（HTTP 429）"
            else -> "上游返回 HTTP $code：$upstream"
        }
        return ModelCallException(sanitize(message, target.apiKey).take(260), retryable = isRetryableStatus(code), statusCode = code)
    }

    private fun networkFailure(target: PurposeConfig, error: IOException): ModelCallException {
        val message = if (error is SocketTimeoutException) {
            "模型服务请求超时，请检查网络后重试"
        } else {
            "模型服务网络请求失败：" + sanitize(error.message.orEmpty().ifBlank { error.javaClass.simpleName }, target.apiKey)
        }
        return ModelCallException(message.take(240), retryable = true)
    }

    private fun upstreamMessage(body: String): String {
        val parsed = runCatching { json.parseToJsonElement(body) as? JsonObject }.getOrNull()
        val message = parsed?.let { root ->
            val error = root["error"]
            when (error) {
                is JsonObject -> (error["message"] as? JsonPrimitive)?.contentOrNull
                is JsonPrimitive -> error.contentOrNull
                else -> null
            } ?: (root["message"] as? JsonPrimitive)?.contentOrNull
                ?: (root["detail"] as? JsonPrimitive)?.contentOrNull
                ?: (root["detail"] as? JsonObject)?.let { (it["message"] as? JsonPrimitive)?.contentOrNull }
        }
        return (message?.takeIf { it.isNotBlank() } ?: body.take(180)).replace("\n", " ").take(180)
    }

    private fun sanitize(text: String, key: String): String = if (key.isBlank()) text else text.replace(key, "***")

    private fun sleepBeforeRetry(attempt: Int) {
        try {
            Thread.sleep(minOf(3000L, 700L * attempt))
        } catch (_: InterruptedException) {
            Thread.currentThread().interrupt()
        }
    }

    private data class HttpResult(val code: Int, val body: String)

    companion object {
        private val JSON_MEDIA = "application/json; charset=utf-8".toMediaType()
    }
}
